"""TDD RED: Der Buch-Job hatte genau einen Versuch pro Tag.

Schlug er fehl, gab es kein Buch und niemand erfuhr davon (live: nach drei
Büchern wochenlang keins mehr). Jetzt gibt es Nachholtermine — aber höchstens
ein Buch pro Tag.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.adapters.services.book_generation_service import generate_daily_book_job
from src.core.domain.entities.book import Book
from src.core.domain.value_objects.language import AgeRange, BookTheme


def _book(published_at: datetime) -> Book:
    return Book(
        id="b1",
        theme=BookTheme.ANIMALS,
        age_range=AgeRange.YOUNG,
        page_count=8,
        price_single=2.99,
        published_at=published_at,
        is_daily_book=True,
    )


def _ctx(newest: Book | None, error: Exception | None = None) -> dict[str, object]:
    service = SimpleNamespace(
        current_daily_book=AsyncMock(return_value=newest),
        generate_daily_book=AsyncMock(return_value=_book(datetime.now(UTC)), side_effect=error),
    )
    return {"book_generation_service": service, "_db_session": AsyncMock()}


async def test_second_run_on_the_same_day_creates_no_second_book() -> None:
    ctx = _ctx(_book(datetime.now(UTC)))
    await generate_daily_book_job(ctx)
    ctx["book_generation_service"].generate_daily_book.assert_not_awaited()  # type: ignore[attr-defined]
    # Lesetransaktion beenden, sonst hängt die Verbindung bis morgen offen
    ctx["_db_session"].rollback.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.parametrize("newest", [None, _book(datetime.now(UTC) - timedelta(days=1))])
async def test_missing_book_is_made_up_for(newest: Book | None) -> None:
    ctx = _ctx(newest)
    await generate_daily_book_job(ctx)
    ctx["book_generation_service"].generate_daily_book.assert_awaited_once()  # type: ignore[attr-defined]
    ctx["_db_session"].commit.assert_awaited_once()  # type: ignore[attr-defined]


async def test_failure_is_logged_as_error(caplog: pytest.LogCaptureFixture) -> None:
    ctx = _ctx(None, RuntimeError("api down"))
    with pytest.raises(RuntimeError):
        await generate_daily_book_job(ctx)
    assert [r.levelname for r in caplog.records if "Daily book failed" in r.message] == ["ERROR"]
