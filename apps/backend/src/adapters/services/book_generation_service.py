"""BookGenerationService — orchestrates the full AI book generation pipeline.

Pipeline:
    1. Pick a random theme + age range.
    2. Generate a German story via the text LLM (OpenAI or local Ollama).
    3. Validate content safety: OpenAI Moderation API (hard gate) followed by
       a GPT child-suitability verdict.
    4. Translate each page into AR, FR, EN via the text LLM.
    5. Generate per-page DALL-E illustrations via IImageService.
    6. Generate TTS audio per page per language via ITTSService (Google Cloud).
    7. Assemble the Book domain entity.
    8. Persist via IBookRepository.set_daily_book.
    9. Return the saved Book.

No FastAPI and no SQLAlchemy imported here — hexagonal architecture principle:
this adapter only depends on domain entities/value-objects, port interfaces and
the OpenAI SDK it wraps.
"""

from __future__ import annotations

import json
import logging
import random
import re
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from ...core.domain.entities.book import Book, BookPage, BookTranslation, PageContent
from ...core.domain.value_objects.language import AgeRange, BookTheme, Language
from ...core.ports.output.i_book_repository import IBookRepository
from ...core.ports.output.i_image_service import IImageService
from ...core.ports.output.i_tts_service import ITTSService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

# Altersband steht in der User-Nachricht (3-5, 5-8 oder 8-10) — hier kein
# fester Bereich, sonst verweigern Modelle Bücher für 8-10-Jährige.
STORY_SYSTEM_PROMPT = """Du bist ein Kinderbuchautor für Kinder von 3 bis 10 Jahren.
STRENGE REGELN:
- Nur kindgerechte, positive Inhalte
- Keine Gewalt, Angst, politische Themen, religiöse Konflikte
- Einfache Sprache (A1-A2 Niveau für Zielgruppe)
- Die Geschichte hat 6 bis 8 Seiten
- Jede Seite: 2-4 Sätze, max 50 Wörter
- Format: Antworte NUR mit validem JSON: {"title": "...", "pages": ["...", "..."]}
"""

SAFETY_CHECK_PROMPT = """Prüfe ob folgender Text kindgerecht ist (für Kinder 3-10 Jahre).
<story>{text}</story>
Antworte NUR mit "SAFE" oder "UNSAFE"."""

TRANSLATION_SYSTEM_PROMPT = """Du bist ein professioneller Übersetzer für Kinderbücher.
Übersetze den deutschen Text ins {language_name}.
Behalte den kindgerechten Ton und einfache Sprache bei.
Antworte NUR mit dem übersetzten Text, ohne Erklärungen."""

# Language name used in the translation prompt (German grammatical form)
_LANGUAGE_NAMES: dict[Language, str] = {
    Language.AR: "Arabische",
    Language.FR: "Französische",
    Language.EN: "Englische",
}

#: Default model for story generation and translations (overridable, e.g. a
#: local Ollama model via settings.llm_story_model).
_MODEL = "gpt-4.1"
#: Cheap OpenAI model for the short SAFE/UNSAFE verdict — always OpenAI.
#: gpt-4.1-mini is retired on 2027-01-14 (developers.openai.com/api/docs/deprecations).
_SAFETY_MODEL = "gpt-6-luna"
#: gpt-6-luna reasons ("medium") by default and would spend the 16-token budget
#: on thinking — empty answer, every book UNSAFE. Empty = parameter not sent.
_SAFETY_REASONING_EFFORT = "none"
_SAFETY_MAX_TOKENS = 16

#: Plausible page count for a picture book; anything outside is a broken answer.
_MIN_PAGES = 3
_MAX_PAGES = 16

#: Reasoning models (Qwen3, DeepSeek-R1 …) prefix answers with <think>…</think>.
_REASONING_BLOCK = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
#: OpenAI Moderation model — free hard gate before the LLM verdict.
_MODERATION_MODEL = "omni-moderation-latest"

#: So viele Entwürfe dürfen auf Freigabe warten. Danach pausiert die Erzeugung,
#: denn Bilder und Ton kosten auch dann Geld, wenn niemand die Bücher liest.
MAX_WAITING_DRAFTS = 3

# Theme → German user prompt fragment
_THEME_PROMPTS: dict[BookTheme, str] = {
    BookTheme.ANIMALS: "Schreibe eine Geschichte über ein Tier im Wald.",
    BookTheme.ADVENTURE: "Schreibe eine Abenteuergeschichte über ein mutiges Kind.",
    BookTheme.FRIENDSHIP: "Schreibe eine Geschichte über Freundschaft zwischen zwei Kindern.",
    BookTheme.NATURE: "Schreibe eine Geschichte über die Natur und die Jahreszeiten.",
    BookTheme.CULTURE: "Schreibe eine Geschichte über verschiedene Kulturen der Welt.",
    BookTheme.VALUES: "Schreibe eine Geschichte über Ehrlichkeit und Hilfsbereitschaft.",
}


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class BookGenerationService:
    """Orchestrates the full AI-powered children's book generation pipeline."""

    def __init__(
        self,
        openai_client: AsyncOpenAI,
        book_repository: IBookRepository,
        tts_service: ITTSService,
        image_service: IImageService,
        price_single: float = 2.99,
        *,
        text_client: AsyncOpenAI | None = None,
        story_model: str = _MODEL,
        safety_model: str = _SAFETY_MODEL,
        reasoning_effort: str = "",
        safety_reasoning_effort: str = _SAFETY_REASONING_EFFORT,
    ) -> None:
        """
        Args:
            openai_client: OpenAI — Moderation und Sicherheitsurteil (immer OpenAI).
            text_client: Story und Übersetzungen; OpenAI oder lokales Modell.
                Ohne Angabe läuft alles über ``openai_client``.
        """
        self._openai = openai_client
        self._text = text_client if text_client is not None else openai_client
        self._story_model = story_model
        self._safety_model = safety_model
        #: Only for the text client (local thinking models).
        self._reasoning_effort = reasoning_effort
        self._safety_reasoning_effort = safety_reasoning_effort
        self._repo = book_repository
        self._tts = tts_service
        self._images = image_service
        self._price_single = price_single

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def skip_reason(self) -> str | None:
        """Warum heute kein (weiteres) Buch entstehen soll — None heißt: erzeugen."""
        latest = await self._repo.latest_created_at()
        if latest is not None and latest.date() == datetime.now(UTC).date():
            return "already generated today"
        waiting = len(await self._repo.list_drafts())
        if waiting >= MAX_WAITING_DRAFTS:
            return f"{waiting} books are waiting for review"
        return None

    async def generate_daily_book(self) -> Book:
        """Full pipeline: story → safety → translations → illustrations → audio → save."""
        theme = random.choice(list(BookTheme))  # noqa: S311
        age_range = random.choice(list(AgeRange))  # noqa: S311
        book_id = str(uuid4())

        logger.info(
            "Generating daily book: theme=%s age_range=%s book_id=%s", theme, age_range, book_id
        )

        # 1. Generate German story
        story_data = await self._generate_story_german(theme, age_range)
        german_title: str = cast(str, story_data["title"])
        german_pages: list[str] = cast(list[str], story_data["pages"])

        # 2. Content safety check (Moderation API gate + GPT verdict) on
        #    everything German that gets published — title included.
        full_text = "\n".join([german_title, *german_pages])
        is_safe = await self._validate_content_safety(full_text)
        if not is_safe:
            raise ValueError("Content safety check failed")

        # 3. Translate title + all pages into AR, FR, EN
        translated: dict[Language, list[str]] = {}
        translated_titles: dict[Language, str] = {}
        for target_lang in (Language.AR, Language.FR, Language.EN):
            translated_titles[target_lang] = await self._translate_page(german_title, target_lang)
            translated_pages: list[str] = []
            for page_text in german_pages:
                translated_text = await self._translate_page(page_text, target_lang)
                translated_pages.append(translated_text)
            translated[target_lang] = translated_pages

        # 3b. Translations are published too (and may come from a small local
        #     model): hard moderation gate BEFORE paying for images and audio.
        translated_texts = [
            text for lang in translated for text in (translated_titles[lang], *translated[lang])
        ]
        if await self._is_flagged(translated_texts):
            logger.warning("Moderation API flagged a translation — rejecting book")
            raise ValueError("Content safety check failed")

        # 4. Build BookPage objects (illustrations + TTS happen per page)
        pages: list[BookPage] = []
        for page_idx, de_text in enumerate(german_pages):
            page_id = str(uuid4())
            page_number = page_idx + 1

            # 4a. Illustration
            illustration_url = await self._images.generate_illustration(
                page_text=de_text,
                theme=theme,
                age_range=age_range,
                page_number=page_number,
                book_id=book_id,
            )

            # 4b. TTS for all 4 languages
            page_contents: list[PageContent] = []
            for lang, text_for_page in [
                (Language.DE, de_text),
                (Language.AR, translated[Language.AR][page_idx]),
                (Language.FR, translated[Language.FR][page_idx]),
                (Language.EN, translated[Language.EN][page_idx]),
            ]:
                tts_result = await self._tts.synthesize(
                    text=text_for_page,
                    language=lang,
                    book_id=book_id,
                    page_number=page_number,
                )
                page_contents.append(
                    PageContent(
                        page_id=page_id,
                        language=lang,
                        text=text_for_page,
                        audio_url=tts_result.audio_url,
                        word_timestamps=tts_result.word_timestamps,
                    )
                )

            pages.append(
                BookPage(
                    id=page_id,
                    book_id=book_id,
                    page_number=page_number,
                    illustration_url=illustration_url,
                    contents=page_contents,
                )
            )

        # 5. Generate cover
        cover_url = await self._images.generate_cover(
            title=german_title,
            theme=theme,
            age_range=age_range,
            book_id=book_id,
        )

        # 6. Build translations for all 4 languages (title only)
        book_translations: list[BookTranslation] = [
            BookTranslation(book_id=book_id, language=Language.DE, title=german_title),
            *(
                BookTranslation(book_id=book_id, language=lang, title=translated_titles[lang])
                for lang in (Language.AR, Language.FR, Language.EN)
            ),
        ]

        # 7. Assemble Book entity
        book = Book(
            id=book_id,
            theme=theme,
            age_range=age_range,
            page_count=len(pages),
            price_single=self._price_single,
            published_at=datetime.now(UTC),
            needs_review=True,
            cover_image_url=cover_url,
            translations=book_translations,
            pages=pages,
        )

        # 8. Persist as draft — it goes public once an admin approves it
        saved_book = await self._repo.save(book)

        logger.info("Book waits for review: id=%s title=%s", saved_book.id, german_title)
        return saved_book

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _chat(
        self,
        user_prompt: str,
        *,
        system_prompt: str | None = None,
        client: AsyncOpenAI | None = None,
        model: str | None = None,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> str:
        """Single chat call; returns the assistant text without reasoning blocks.

        Defaults to the text client + story model; the safety verdict passes
        the OpenAI client explicitly.
        """
        messages: list[ChatCompletionMessageParam] = []
        if system_prompt is not None:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        options: dict[str, Any] = {}
        if json_mode:
            options["response_format"] = {"type": "json_object"}
        if client is None and self._reasoning_effort:
            options["reasoning_effort"] = self._reasoning_effort
        target = client if client is not None else self._text
        response = await target.chat.completions.create(
            model=model or self._story_model,
            max_tokens=max_tokens,
            messages=messages,
            **options,
        )
        content = response.choices[0].message.content
        if content is None:
            raise ValueError("LLM returned an empty chat completion")
        return _REASONING_BLOCK.sub("", content).strip()

    async def _generate_story_german(
        self, theme: BookTheme, age_range: AgeRange
    ) -> dict[str, object]:
        """Call GPT to generate a German children's story.

        Returns a dict with keys 'title' (str) and 'pages' (list[str]).
        Retries once if the response cannot be parsed as JSON.
        """
        user_prompt = _THEME_PROMPTS.get(theme, "Schreibe eine Kindergeschichte.")
        user_prompt += f" Die Geschichte ist für Kinder im Alter von {age_range} Jahren."

        for attempt in range(2):
            raw_text = await self._chat(
                user_prompt, system_prompt=STORY_SYSTEM_PROMPT, json_mode=True
            )

            try:
                return self._validate_story(self._parse_json_response(raw_text))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                if attempt == 0:
                    logger.warning("Story JSON parse failed (attempt 1), retrying: %s", exc)
                    continue
                raise ValueError(
                    f"LLM returned invalid story JSON after retry: {raw_text!r}"
                ) from exc

        # Unreachable, but satisfies mypy
        raise RuntimeError("Unexpected code path in _generate_story_german")

    async def _translate_page(self, german_text: str, target_language: Language) -> str:
        """Translate a single page (or title) from German to target_language."""
        language_name = _LANGUAGE_NAMES.get(target_language)
        if language_name is None:
            raise ValueError(f"Cannot translate to source language: {target_language}")
        system_prompt = TRANSLATION_SYSTEM_PROMPT.format(language_name=language_name)

        translated = await self._chat(german_text, system_prompt=system_prompt, max_tokens=512)
        if not translated:
            raise ValueError(f"LLM returned an empty translation ({target_language})")
        return translated

    async def _validate_content_safety(self, text: str) -> bool:
        """Two-stage safety check, both via OpenAI.

        1. Moderation API (free) — hard gate against harmful content.
        2. GPT verdict — child-suitability for ages 3-8 ("SAFE"/"UNSAFE"),
           which the Moderation categories alone do not cover.
        """
        if await self._is_flagged([text]):
            logger.warning("Moderation API flagged generated story — rejecting book")
            return False

        prompt = SAFETY_CHECK_PROMPT.format(text=text)
        options: dict[str, Any] = {}
        if self._safety_reasoning_effort:
            options["reasoning_effort"] = self._safety_reasoning_effort
        # Reasoning models reject max_tokens; max_completion_tokens works for all.
        response = await self._openai.chat.completions.create(
            model=self._safety_model,
            max_completion_tokens=_SAFETY_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
            **options,
        )
        verdict = response.choices[0].message.content or ""
        return verdict.strip().upper() == "SAFE"

    async def _is_flagged(self, texts: list[str]) -> bool:
        """OpenAI Moderation (multilingual, free) — True if any text is flagged."""
        moderation = await self._openai.moderations.create(
            model=_MODERATION_MODEL,
            input=texts,
        )
        return any(result.flagged for result in moderation.results)

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_story(story: dict[str, object]) -> dict[str, object]:
        """Reject structurally broken stories (small models drift from the format)."""
        title = story["title"]
        pages = story["pages"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError("story title missing")
        if not isinstance(pages, list) or not _MIN_PAGES <= len(pages) <= _MAX_PAGES:
            raise ValueError("story page count out of range")
        if not all(isinstance(p, str) and p.strip() for p in pages):
            raise ValueError("story pages must be non-empty strings")
        return {"title": title.strip(), "pages": [p.strip() for p in pages]}

    @staticmethod
    def _parse_json_response(raw: str) -> dict[str, object]:
        """Extract JSON from the model response.

        Handles cases where the model wraps the JSON in markdown code fences
        (```json ... ```) or adds explanatory text before/after.
        """
        # 1. Try to parse as-is
        try:
            return cast(dict[str, object], json.loads(raw))
        except json.JSONDecodeError:
            pass

        # 2. Strip markdown code fences
        fence_match = re.search(r"```(?:json)?\s*([\s\S]+?)```", raw)
        if fence_match:
            return cast(dict[str, object], json.loads(fence_match.group(1).strip()))

        # 3. Extract the first {...} block
        brace_match = re.search(r"\{[\s\S]+\}", raw)
        if brace_match:
            return cast(dict[str, object], json.loads(brace_match.group(0)))

        raise json.JSONDecodeError("No JSON object found in model response", raw, 0)


# ---------------------------------------------------------------------------
# ARQ background job
# ---------------------------------------------------------------------------


async def generate_daily_book_job(ctx: dict) -> None:  # type: ignore[type-arg]
    """ARQ job entry point.

    The ARQ worker must populate ctx['book_generation_service'] with a
    fully-initialised BookGenerationService instance and ctx['_db_session']
    with the worker session before enqueueing this job.
    """
    service: BookGenerationService = ctx["book_generation_service"]
    session = ctx["_db_session"]
    # Repositories only flush — the job owns the transaction boundary.
    try:
        reason = await service.skip_reason()
        if reason is not None:
            logger.info("No new book: %s", reason)
            await session.rollback()
            return
        book = await service.generate_daily_book()
        await session.commit()
    except BaseException:
        logger.exception("Daily book failed — next scheduled run tries again")
        await session.rollback()
        raise
    logger.info("Daily book generated: %s", book.id)
