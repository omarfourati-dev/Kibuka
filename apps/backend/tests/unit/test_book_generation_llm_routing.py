"""Buch-Pipeline mit getrenntem Text-LLM — TDD RED.

Story und Übersetzungen dürfen auf ein lokales Modell (Ollama) umziehen;
Moderation und Sicherheitsurteil bleiben bei OpenAI, damit die
Kindersicherheit nie allein an einem kleinen Modell hängt.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.services.book_generation_service import BookGenerationService
from src.core.domain.value_objects.language import AgeRange, BookTheme, Language
from src.core.ports.output.i_tts_service import TTSResult

_STORY = {"title": "Der kleine Igel", "pages": ["Seite eins.", "Seite zwei.", "Seite drei."]}


def _completion(text: str) -> MagicMock:
    completion = MagicMock()
    completion.choices = [MagicMock(message=MagicMock(content=text))]
    return completion


def _text_client(responses: list[str]) -> MagicMock:
    """Lokaler Client: liefert der Reihe nach die Antworten, danach Übersetzungen."""
    queue = list(responses)

    async def create(*args: object, **kwargs: object) -> MagicMock:  # noqa: ARG001
        return _completion(queue.pop(0) if queue else "Übersetzt")

    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=create)
    client.moderations.create = AsyncMock(side_effect=AssertionError("Moderation nie lokal"))
    return client


def _openai_client(verdict: str = "SAFE", flagged: bool = False) -> MagicMock:
    client = MagicMock()
    client.chat.completions.create = AsyncMock(return_value=_completion(verdict))
    moderation = MagicMock()
    moderation.results = [MagicMock(flagged=flagged)]
    client.moderations.create = AsyncMock(return_value=moderation)
    return client


def _service(
    text_client: MagicMock,
    openai_client: MagicMock,
    reasoning_effort: str = "",
    **extra: str,
) -> BookGenerationService:
    tts = AsyncMock()
    tts.synthesize = AsyncMock(
        side_effect=lambda text, language, book_id, page_number: TTSResult(  # noqa: ARG005
            audio_data=b"a", audio_url="https://x/a.mp3", word_timestamps=[], language=language
        )
    )
    images = AsyncMock()
    images.generate_illustration = AsyncMock(return_value="https://x/i.png")
    images.generate_cover = AsyncMock(return_value="https://x/c.png")
    repo = AsyncMock()
    repo.save = AsyncMock(side_effect=lambda book: book)
    return BookGenerationService(
        openai_client=openai_client,
        text_client=text_client,
        story_model="qwen3:8b",
        safety_model="gpt-6-luna",
        reasoning_effort=reasoning_effort,
        **extra,  # type: ignore[arg-type]
        book_repository=repo,
        tts_service=tts,
        image_service=images,
    )


class TestRouting:
    @pytest.mark.asyncio
    async def test_story_and_translations_run_on_text_client_with_story_model(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai).generate_daily_book()

        models = {c.kwargs["model"] for c in text.chat.completions.create.call_args_list}
        assert models == {"qwen3:8b"}
        # 1 Story + 3 Sprachen × (3 Seiten + Titel)
        assert text.chat.completions.create.await_count == 1 + 3 * 4

    @pytest.mark.asyncio
    async def test_moderation_and_safety_verdict_stay_on_openai(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai).generate_daily_book()

        # Story-Gate + Übersetzungs-Gate
        assert openai.moderations.create.await_count == 2
        openai.chat.completions.create.assert_awaited_once()
        assert openai.chat.completions.create.call_args.kwargs["model"] == "gpt-6-luna"

    @pytest.mark.asyncio
    async def test_unsafe_openai_verdict_blocks_local_story(self) -> None:
        text = _text_client([json.dumps(_STORY)])

        with pytest.raises(ValueError, match="Content safety check failed"):
            await _service(text, _openai_client(verdict="UNSAFE")).generate_daily_book()

    @pytest.mark.asyncio
    async def test_story_request_asks_for_json_object(self) -> None:
        """Kleine Modelle halten das Format nur mit JSON-Modus zuverlässig ein."""
        text = _text_client([json.dumps(_STORY)])

        await _service(text, _openai_client())._generate_story_german(
            BookTheme.ANIMALS, AgeRange.YOUNG
        )

        kwargs = text.chat.completions.create.call_args_list[0].kwargs
        assert kwargs["response_format"] == {"type": "json_object"}


class TestSmallModelOutput:
    @pytest.mark.asyncio
    async def test_reasoning_block_is_stripped_from_story(self) -> None:
        """Qwen3 & Co. schreiben <think>…</think> vor die Antwort."""
        text = _text_client(["<think>Ich plane die Geschichte …</think>\n" + json.dumps(_STORY)])

        story = await _service(text, _openai_client())._generate_story_german(
            BookTheme.ANIMALS, AgeRange.YOUNG
        )

        assert story["title"] == "Der kleine Igel"

    @pytest.mark.asyncio
    async def test_reasoning_block_is_stripped_from_translation(self) -> None:
        text = _text_client(["<think>kurz überlegen</think>\nThe little hedgehog"])

        result = await _service(text, _openai_client())._translate_page(
            "Der kleine Igel", Language.EN
        )

        assert result == "The little hedgehog"

    @pytest.mark.asyncio
    async def test_story_with_wrong_structure_is_retried(self) -> None:
        """Seiten als Objekte statt Strings würden später still kaputte Bücher erzeugen."""
        broken = json.dumps({"title": "X", "pages": [{"text": "Seite"}]})
        text = _text_client([broken, json.dumps(_STORY)])

        story = await _service(text, _openai_client())._generate_story_german(
            BookTheme.ANIMALS, AgeRange.YOUNG
        )

        assert story["pages"] == _STORY["pages"]

    @pytest.mark.asyncio
    async def test_story_without_pages_fails_after_retry(self) -> None:
        empty = json.dumps({"title": "X", "pages": []})
        text = _text_client([empty, empty])

        with pytest.raises(ValueError, match="invalid story"):
            await _service(text, _openai_client())._generate_story_german(
                BookTheme.ANIMALS, AgeRange.YOUNG
            )

    @pytest.mark.asyncio
    async def test_empty_translation_is_rejected(self) -> None:
        """Leere Übersetzung = leere Seite im Buch — lieber den Job scheitern lassen."""
        text = _text_client(["<think>…</think>   "])

        with pytest.raises(ValueError, match="empty"):
            await _service(text, _openai_client())._translate_page("Hallo", Language.FR)


class TestBackwardCompatibility:
    @pytest.mark.asyncio
    async def test_without_text_client_everything_runs_on_openai(self) -> None:
        openai = _openai_client()
        queue = [json.dumps(_STORY), "SAFE"]

        async def create(*args: object, **kwargs: object) -> MagicMock:  # noqa: ARG001
            return _completion(queue.pop(0) if queue else "Translated")

        openai.chat.completions.create = AsyncMock(side_effect=create)
        repo = AsyncMock()
        repo.save = AsyncMock(side_effect=lambda book: book)
        tts = AsyncMock()
        tts.synthesize = AsyncMock(
            side_effect=lambda text, language, book_id, page_number: TTSResult(  # noqa: ARG005
                audio_data=b"a", audio_url="u", word_timestamps=[], language=language
            )
        )
        svc = BookGenerationService(
            openai_client=openai,
            book_repository=repo,
            tts_service=tts,
            image_service=AsyncMock(),
        )

        await svc.generate_daily_book()

        story_call = openai.chat.completions.create.call_args_list[0]
        assert story_call.kwargs["model"] == "gpt-4.1"


class TestReasoningEffort:
    """Lokale Denk-Modelle (Qwen3.5, Gemma 4) verbrauchen ohne
    reasoning_effort=none das ganze Token-Budget fürs Nachdenken —
    gemessen auf myvps: 600 Tokens, leere Antwort."""

    @pytest.mark.asyncio
    async def test_text_calls_carry_configured_reasoning_effort(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()
        svc = _service(text, openai, reasoning_effort="none")

        await svc.generate_daily_book()

        for call in text.chat.completions.create.call_args_list:
            assert call.kwargs["reasoning_effort"] == "none"

    @pytest.mark.asyncio
    async def test_safety_verdict_does_not_think_away_its_token_budget(self) -> None:
        """gpt-6-luna denkt sonst mittelstark nach: Die 16 Token wären verbraucht,
        die Antwort leer, jedes Buch UNSAFE. Live geprüft am 18.12.2026: nur
        max_completion_tokens + reasoning_effort=none liefert SAFE/UNSAFE."""
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai).generate_daily_book()

        kwargs = openai.chat.completions.create.call_args.kwargs
        assert kwargs["reasoning_effort"] == "none"
        assert kwargs["max_completion_tokens"] == 16
        assert "max_tokens" not in kwargs

    @pytest.mark.asyncio
    async def test_safety_reasoning_effort_can_be_left_out(self) -> None:
        """Für Nicht-Denk-Modelle (SAFETY_REASONING_EFFORT leer)."""
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai, safety_reasoning_effort="").generate_daily_book()

        assert "reasoning_effort" not in openai.chat.completions.create.call_args.kwargs

    @pytest.mark.asyncio
    async def test_text_client_keeps_max_tokens(self) -> None:
        """Ollama und gpt-4.1 kennen max_tokens — nur das Urteil wechselt."""
        text = _text_client([json.dumps(_STORY)])

        await _service(text, _openai_client()).generate_daily_book()

        for call in text.chat.completions.create.call_args_list:
            assert "max_tokens" in call.kwargs
            assert "max_completion_tokens" not in call.kwargs

    @pytest.mark.asyncio
    async def test_no_reasoning_effort_by_default(self) -> None:
        text = _text_client([json.dumps(_STORY)])

        await _service(text, _openai_client()).generate_daily_book()

        assert "reasoning_effort" not in text.chat.completions.create.call_args.kwargs


class TestSafetyCoversEverythingPublished:
    """Titel und Übersetzungen erscheinen im Buch — sie müssen durch dieselbe
    harte Moderation wie die deutschen Seiten (Übersetzungen schreibt ggf.
    ein kleines lokales Modell)."""

    @pytest.mark.asyncio
    async def test_title_is_part_of_the_first_safety_gate(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai).generate_daily_book()

        first_input = openai.moderations.create.call_args_list[0].kwargs["input"]
        assert "Der kleine Igel" in str(first_input)
        verdict_prompt = openai.chat.completions.create.call_args.kwargs["messages"][-1]["content"]
        assert "Der kleine Igel" in verdict_prompt

    @pytest.mark.asyncio
    async def test_translations_pass_moderation(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()

        await _service(text, openai).generate_daily_book()

        moderated = " ".join(
            str(c.kwargs["input"]) for c in openai.moderations.create.call_args_list
        )
        assert "Übersetzt" in moderated

    @pytest.mark.asyncio
    async def test_flagged_translation_blocks_the_book(self) -> None:
        text = _text_client([json.dumps(_STORY)])
        openai = _openai_client()
        clean = MagicMock(results=[MagicMock(flagged=False)])
        flagged = MagicMock(results=[MagicMock(flagged=False), MagicMock(flagged=True)])
        openai.moderations.create = AsyncMock(side_effect=[clean, flagged])
        svc = _service(text, openai)

        with pytest.raises(ValueError, match="Content safety check failed"):
            await svc.generate_daily_book()
        svc._repo.save.assert_not_awaited()


class TestStoryPrompt:
    """Gefunden bei der Messung auf myvps: qwen3.5 verweigerte 8–10 Jahre,
    weil der System-Prompt fest "3-8 Jahre" vorgab; ohne Seitenzahl lieferten
    kleine Modelle oft nur 1–2 Seiten."""

    @staticmethod
    async def _story_messages(age: AgeRange) -> list[dict[str, str]]:
        text = _text_client([json.dumps(_STORY)])
        await _service(text, _openai_client())._generate_story_german(BookTheme.VALUES, age)
        return text.chat.completions.create.call_args.kwargs["messages"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("age", list(AgeRange))
    async def test_prompt_never_contradicts_the_requested_age(self, age: AgeRange) -> None:
        messages = await self._story_messages(age)
        system = messages[0]["content"]
        assert "3-8" not in system
        assert age.value in " ".join(m["content"] for m in messages)

    @pytest.mark.asyncio
    async def test_prompt_states_the_page_count(self) -> None:
        messages = await self._story_messages(AgeRange.YOUNG)
        assert "6 bis 8 Seiten" in messages[0]["content"]

    def test_safety_prompt_covers_the_oldest_age_band(self) -> None:
        from src.adapters.services.book_generation_service import SAFETY_CHECK_PROMPT

        assert "3-10" in SAFETY_CHECK_PROMPT
