"""TDD RED: Der Buch-Job hatte genau einen Versuch pro Tag.

Schlug er fehl, gab es kein Buch und niemand erfuhr davon (live: nach drei
Büchern wochenlang keins mehr). Jetzt gibt es Nachholtermine — aber höchstens
ein Buch pro Tag, und keins mehr, wenn schon mehrere auf Freigabe warten
(Bilder und Ton kosten Geld).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.services.book_generation_service import (
    MAX_WAITING_DRAFTS,
    BookGenerationService,
    generate_daily_book_job,
)


def _ctx(
    latest: datetime | None, *, drafts: int = 0, error: Exception | None = None
) -> dict[str, object]:
    repo = SimpleNamespace(
        latest_created_at=AsyncMock(return_value=latest),
        list_drafts=AsyncMock(return_value=[MagicMock()] * drafts),
    )
    service = BookGenerationService(
        openai_client=MagicMock(),
        book_repository=repo,  # type: ignore[arg-type]
        tts_service=MagicMock(),
        image_service=MagicMock(),
    )
    service.generate_daily_book = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(id="neu"), side_effect=error
    )
    return {"book_generation_service": service, "_db_session": AsyncMock()}


@pytest.mark.parametrize(
    ("latest", "drafts"),
    [
        (datetime.now(UTC), 0),
        (datetime.now(UTC), 1),
        (datetime.now(UTC) - timedelta(days=1), MAX_WAITING_DRAFTS),
    ],
)
async def test_no_book_when_made_today_or_too_many_wait(latest: datetime, drafts: int) -> None:
    ctx = _ctx(latest, drafts=drafts)
    await generate_daily_book_job(ctx)
    ctx["book_generation_service"].generate_daily_book.assert_not_awaited()  # type: ignore[attr-defined]
    # Lesetransaktion beenden, sonst hängt die Verbindung bis morgen offen
    ctx["_db_session"].rollback.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.parametrize("latest", [None, datetime.now(UTC) - timedelta(days=1)])
async def test_missing_book_is_made_up_for(latest: datetime | None) -> None:
    ctx = _ctx(latest, drafts=MAX_WAITING_DRAFTS - 1)
    await generate_daily_book_job(ctx)
    ctx["book_generation_service"].generate_daily_book.assert_awaited_once()  # type: ignore[attr-defined]
    ctx["_db_session"].commit.assert_awaited_once()  # type: ignore[attr-defined]


async def test_failure_is_logged_as_error(caplog: pytest.LogCaptureFixture) -> None:
    ctx = _ctx(None, error=RuntimeError("api down"))
    with pytest.raises(RuntimeError):
        await generate_daily_book_job(ctx)
    assert [r.levelname for r in caplog.records if "Daily book failed" in r.message] == ["ERROR"]
