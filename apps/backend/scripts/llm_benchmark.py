"""Messung: Buchgeschichte + Übersetzungen mit OpenAI vs. lokalem Modell.

Nutzt exakt den Produktionspfad des BookGenerationService (Prompt, JSON-Modus,
Validierung, <think>-Filter) und schreibt Dauer, Formatregeln und die
vollständigen Texte als Markdown — die Sprachqualität beurteilt ein Mensch.

Beispiele (aus apps/backend):
    python scripts/llm_benchmark.py --model gpt-4.1-mini --runs 3
    python scripts/llm_benchmark.py --base-url http://localhost:11434/v1 \
        --model qwen3:8b --runs 3

Der OpenAI-Key wird nur intern gelesen (~/.claude/dp/tokens-for-scripts.json,
Eintrag "openai" → "token"; Fallback Env OPENAI_API_KEY) und nie ausgegeben.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import AsyncOpenAI  # noqa: E402

from src.adapters.services.book_generation_service import (  # noqa: E402
    BookGenerationService,
)
from src.core.domain.value_objects.language import AgeRange, BookTheme, Language  # noqa: E402

_TOKEN_FILE = Path.home() / ".claude" / "dp" / "tokens-for-scripts.json"
_ARABIC = re.compile(r"[؀-ۿ]")
_CJK = re.compile(r"[぀-ヿ一-鿿]")


def _openai_key() -> str | None:
    try:
        data = json.loads(_TOKEN_FILE.read_text(encoding="utf-8"))
        key = data.get("openai", {}).get("token")
        if key:
            return str(key)
    except (OSError, ValueError):
        pass
    return os.environ.get("OPENAI_API_KEY") or None


def _client(base_url: str, timeout: float) -> AsyncOpenAI:
    if base_url:
        return AsyncOpenAI(base_url=base_url, api_key="local-llm", timeout=timeout)
    key = _openai_key()
    if key is None:
        sys.exit("Kein OpenAI-Key gefunden (tokens-for-scripts.json → openai.token).")
    return AsyncOpenAI(api_key=key, timeout=timeout)


def _page_issues(pages: list[str]) -> list[str]:
    issues = []
    for i, page in enumerate(pages, 1):
        words = len(page.split())
        sentences = len(re.findall(r"[.!?](\s|$)", page))
        if words > 50:
            issues.append(f"Seite {i}: {words} Wörter (> 50)")
        if not 2 <= sentences <= 4:
            issues.append(f"Seite {i}: {sentences} Sätze (Regel 2–4)")
        if _CJK.search(page):
            issues.append(f"Seite {i}: chinesische/japanische Zeichen")
    return issues


async def _one_run(
    service: BookGenerationService, theme: BookTheme, age: AgeRange, languages: list[Language]
) -> dict[str, Any]:
    t0 = time.perf_counter()
    story = await service._generate_story_german(theme, age)
    story_s = time.perf_counter() - t0
    pages: list[str] = story["pages"]  # type: ignore[assignment]
    result: dict[str, Any] = {
        "theme": theme.value,
        "age": age.value,
        "title": story["title"],
        "pages": pages,
        "story_seconds": round(story_s, 1),
        "issues": _page_issues(pages),
        "translations": {},
    }
    for lang in languages:
        t1 = time.perf_counter()
        texts = [await service._translate_page(p, lang) for p in [str(story["title"]), *pages]]
        seconds = time.perf_counter() - t1
        if lang is Language.AR and not all(_ARABIC.search(t) for t in texts):
            result["issues"].append("AR: Text ohne arabische Schrift")
        if any(_CJK.search(t) for t in texts):
            result["issues"].append(f"{lang.value}: chinesische/japanische Zeichen")
        result["translations"][lang.value] = {"seconds": round(seconds, 1), "texts": texts}
    return result


def _markdown(label: str, runs: list[dict[str, Any]], errors: list[str]) -> str:
    lines = [f"# LLM-Messung: {label}", ""]
    ok = [r for r in runs]
    if ok:
        story = sorted(r["story_seconds"] for r in ok)
        lines.append(f"- Läufe ok: {len(ok)}, Fehler: {len(errors)}")
        lines.append(
            f"- Story-Dauer (s): min {story[0]}, median {story[len(story) // 2]}, max {story[-1]}"
        )
        for lang in ok[0]["translations"]:
            secs = sorted(r["translations"][lang]["seconds"] for r in ok)
            lines.append(
                f"- Übersetzung {lang} (Titel + alle Seiten, s): median {secs[len(secs) // 2]}"
            )
    for e in errors:
        lines.append(f"- FEHLER: {e}")
    for i, r in enumerate(ok, 1):
        lines += ["", f"## Lauf {i}: {r['theme']}, {r['age']} Jahre — {r['story_seconds']} s", ""]
        lines.append(f"**{r['title']}**")
        lines += [f"{n}. {p}" for n, p in enumerate(r["pages"], 1)]
        lines.append("")
        lines.append("Regelverstöße: " + ("; ".join(r["issues"]) or "keine"))
        for lang, tr in r["translations"].items():
            lines += ["", f"### {lang.upper()} ({tr['seconds']} s)", ""]
            lines += [f"- {t}" for t in tr["texts"]]
    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="", help="leer = OpenAI")
    parser.add_argument("--model", required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--languages", default="ar,fr,en")
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--reasoning-effort", default="", help='lokal meist "none"')
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    client = _client(args.base_url, args.timeout)
    service = BookGenerationService(
        openai_client=client,
        text_client=client,
        story_model=args.model,
        reasoning_effort=args.reasoning_effort,
        book_repository=AsyncMock(),
        tts_service=AsyncMock(),
        image_service=AsyncMock(),
    )
    languages = [Language(code) for code in args.languages.split(",") if code]
    plan = [
        (BookTheme.ANIMALS, AgeRange.YOUNG),
        (BookTheme.FRIENDSHIP, AgeRange.MIDDLE),
        (BookTheme.VALUES, AgeRange.OLDER),
        (BookTheme.NATURE, AgeRange.YOUNG),
        (BookTheme.ADVENTURE, AgeRange.MIDDLE),
    ]
    runs, errors = [], []
    for i in range(args.runs):
        theme, age = plan[i % len(plan)]
        try:
            runs.append(await _one_run(service, theme, age, languages))
            print(f"Lauf {i + 1}: Story {runs[-1]['story_seconds']} s", flush=True)
        except Exception as exc:  # noqa: BLE001 — Messung soll weiterlaufen
            errors.append(f"Lauf {i + 1}: {type(exc).__name__}: {str(exc)[:200]}")
            print(errors[-1], flush=True)

    report = _markdown(f"{args.model} ({args.base_url or 'OpenAI'})", runs, errors)
    out = Path(args.out or f"llm-benchmark-{re.sub(r'[^a-z0-9]+', '-', args.model.lower())}.md")
    out.write_text(report, encoding="utf-8")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    asyncio.run(main())
