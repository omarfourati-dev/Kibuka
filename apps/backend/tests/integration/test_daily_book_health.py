"""TDD RED: /health sagte immer „ok“, auch wenn wochenlang kein Buch kam.

Eigener Endpunkt, damit das Monitoring Alarm schlagen kann, ohne dass der
Container-Healthcheck deswegen den Webserver neu startet.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.adapters.input.api.v1.books import get_book_repository
from src.adapters.input.api.v1.health import router


def _get(published_at: datetime | None) -> tuple[int, dict[str, object]]:
    book = SimpleNamespace(published_at=published_at) if published_at else None
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_book_repository] = lambda: SimpleNamespace(
        get_daily_book=AsyncMock(return_value=book)
    )
    response = TestClient(app).get("/api/v1/health/daily-book")
    return response.status_code, response.json()


def test_fresh_book_is_ok() -> None:
    status, body = _get(datetime.now(UTC) - timedelta(hours=25))
    assert status == 200
    assert body["status"] == "ok"


@pytest.mark.parametrize("age", [timedelta(hours=31), timedelta(days=50)])
def test_old_book_is_an_outage(age: timedelta) -> None:
    status, body = _get(datetime.now(UTC) - age)
    assert status == 503
    assert body["status"] == "stale"


def test_no_book_at_all_is_an_outage() -> None:
    assert _get(None)[0] == 503


def test_timestamp_without_zone_counts_as_utc() -> None:
    naive = (datetime.now(UTC) - timedelta(hours=1)).replace(tzinfo=None)
    assert _get(naive)[0] == 200
