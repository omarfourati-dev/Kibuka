from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from .....core.ports.output.i_book_repository import IBookRepository
from .books import get_book_repository

router = APIRouter(tags=["health"])

# Versuche um 6, 8, 10 und 14 Uhr UTC: Nach 30 Stunden sind mindestens zwei
# Nachholtermine verstrichen — vorher wäre es ein Fehlalarm
DAILY_BOOK_MAX_AGE = timedelta(hours=30)


@router.get("/health")
async def health_check() -> Any:
    return {"status": "ok", "service": "omars-app-backend"}


@router.get("/health/daily-book")
async def daily_book_health(
    response: Response,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
) -> Any:
    """Fürs Monitoring: 503, wenn zu lange kein neues Tagesbuch erschien."""
    book = await repo.get_daily_book()
    published_at = book.published_at if book else None
    if published_at and published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    fresh = published_at is not None and datetime.now(UTC) - published_at <= DAILY_BOOK_MAX_AGE
    if not fresh:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if fresh else "stale",
        "published_at": published_at.isoformat() if published_at else None,
    }
