"""Books API endpoints — public catalog + protected reading."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.adapters.input.api.dependencies import (
    get_current_user,
    get_optional_current_user,
    get_user_repository,
)
from src.adapters.input.api.rate_limit import rate_limit
from src.adapters.output.persistence.repositories.book_report_repository import (
    SqlBookReportRepository,
)
from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
from src.adapters.output.persistence.repositories.book_subscription_repository import (
    SqlBookSubscriptionRepository,
)
from src.adapters.output.persistence.repositories.reading_progress_repository import (
    SqlReadingProgressRepository,
)
from src.core.domain.entities.book import Book, BookPage
from src.core.domain.entities.book_report import BookReport, BookReportReason
from src.core.domain.entities.child_profile import ReadingProgress
from src.core.domain.value_objects.language import AgeRange, BookTheme, Language
from src.core.ports.output.i_book_report_repository import IBookReportRepository
from src.core.ports.output.i_book_repository import IBookRepository
from src.core.ports.output.i_book_subscription_repository import IBookSubscriptionRepository
from src.core.ports.output.i_reading_progress_repository import IReadingProgressRepository
from src.core.ports.output.i_user_repository import IUserRepository
from src.infrastructure.database import get_db

__all__ = ["get_current_user", "get_optional_current_user", "router"]

router = APIRouter(prefix="/books", tags=["books"])

logger = logging.getLogger(__name__)

# Auch ohne Konto möglich, darum gegen Massen-Meldungen gedrosselt
report_rate_limit = rate_limit("book-report", 10, 3600)


# ---------------------------------------------------------------------------
# Dependency helpers
# ---------------------------------------------------------------------------


async def get_book_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IBookRepository:
    """Real SQL wiring; tests replace this via dependency override."""
    return SqlBookRepository(session=session)


async def get_book_report_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IBookReportRepository:
    return SqlBookReportRepository(session=session)


async def get_book_subscription_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IBookSubscriptionRepository:
    """Abo-Status für den Lesezugriff; tests replace this via dependency override."""
    return SqlBookSubscriptionRepository(session=session)


async def get_progress_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IReadingProgressRepository:
    """Persistenter Lesefortschritt; tests replace this via dependency override."""
    return SqlReadingProgressRepository(session=session)


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class WordTimestampResponse(BaseModel):
    # camelCase — der Web-Reader (audio-sync.ts) konsumiert startTime/endTime in ms
    word: str
    startTime: int
    endTime: int


class BookPageResponse(BaseModel):
    """Seiteninhalte als Sprach-Maps — der Vertrag des Web-Readers."""

    page_number: int
    illustration_url: str | None = None
    texts: dict[str, str] = {}
    audio_urls: dict[str, str] = {}
    word_timestamps: dict[str, list[WordTimestampResponse]] = {}


class BookSummaryResponse(BaseModel):
    id: str
    theme: str
    age_range: str
    cover_image_url: str | None = None
    is_daily_book: bool
    published_at: str
    page_count: int
    price_single: float
    titles: dict[str, str]
    # Damit Bibliothek/Startseite zeigen können, was dem Nutzer gehört
    is_purchased: bool = False


class BookDetailResponse(BookSummaryResponse):
    # is_purchased kommt aus der Summary-Basisklasse
    preview_pages: list[BookPageResponse]


class BookFullResponse(BookSummaryResponse):
    pages: list[BookPageResponse]


class PaginatedBooksResponse(BaseModel):
    # "items" ist der Vertrag des Web-Frontends (LibraryPage/HomePage)
    items: list[BookSummaryResponse]
    total: int
    page: int
    page_size: int


class ProgressRequest(BaseModel):
    current_page: int
    child_profile_id: str | None = None


class ReportRequest(BaseModel):
    reason: BookReportReason
    message: str | None = Field(default=None, max_length=1000)


class ProgressResponse(BaseModel):
    book_id: str
    current_page: int
    completed: bool


# ---------------------------------------------------------------------------
# Mapping helpers
# ---------------------------------------------------------------------------


def _page_to_response(page: BookPage) -> BookPageResponse:
    texts: dict[str, str] = {}
    audio_urls: dict[str, str] = {}
    word_timestamps: dict[str, list[WordTimestampResponse]] = {}
    for c in page.contents:
        lang = c.language.value
        texts[lang] = c.text
        if c.audio_url:
            audio_urls[lang] = c.audio_url
        word_timestamps[lang] = [
            WordTimestampResponse(
                word=ts.word,
                startTime=ts.start_time_ms,
                endTime=ts.end_time_ms,
            )
            for ts in c.word_timestamps
        ]
    return BookPageResponse(
        page_number=page.page_number,
        illustration_url=page.illustration_url,
        texts=texts,
        audio_urls=audio_urls,
        word_timestamps=word_timestamps,
    )


def _book_to_summary(book: Book, *, is_purchased: bool = False) -> BookSummaryResponse:
    return BookSummaryResponse(
        id=book.id,
        theme=str(book.theme),
        age_range=str(book.age_range),
        cover_image_url=book.cover_image_url,
        is_daily_book=book.is_daily_book,
        published_at=book.published_at.isoformat(),
        page_count=book.page_count,
        price_single=book.price_single,
        titles={str(t.language): t.title for t in book.translations},
        is_purchased=is_purchased,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/daily", response_model=BookSummaryResponse)
async def get_daily_book(
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    _user: Annotated[str | None, Depends(get_optional_current_user)] = None,
) -> BookSummaryResponse:
    """Return today's free daily book. Public endpoint."""
    book = await repo.get_daily_book()
    if book is None:
        raise HTTPException(status_code=404, detail="No daily book available")
    return _book_to_summary(book)


@router.get("", response_model=PaginatedBooksResponse)
async def list_books(
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    user_repo: Annotated[IUserRepository, Depends(get_user_repository)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_book_subscription_repository)],
    user_id: Annotated[str | None, Depends(get_optional_current_user)] = None,
    language: Annotated[Language | None, Query()] = None,
    age_range: Annotated[AgeRange | None, Query()] = None,
    theme: Annotated[BookTheme | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedBooksResponse:
    """List all books with optional filters. Public endpoint; signed-in
    users get their purchases marked (admins see everything as owned)."""
    books, total = await repo.list_books(
        language=language,
        age_range=age_range,
        theme=theme,
        page=page,
        page_size=page_size,
    )
    full_access = bool(user_id) and await _has_full_access(user_id or "", user_repo, subs)
    items: list[BookSummaryResponse] = []
    for b in books:
        purchased = bool(user_id) and (
            full_access or await repo.is_purchased_by_user(b.id, user_id or "")
        )
        items.append(_book_to_summary(b, is_purchased=purchased))
    return PaginatedBooksResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


async def _is_active_admin(user_repo: IUserRepository, user_id: str) -> bool:
    """Admins read every book without purchase."""
    user = await user_repo.get_by_id(user_id)
    return user is not None and user.is_active and user.is_admin


async def _has_full_access(
    user_id: str, user_repo: IUserRepository, subs: IBookSubscriptionRepository
) -> bool:
    """Vollzugriff auf alle Bücher: aktive Admins und aktive Abonnenten."""
    if await _is_active_admin(user_repo, user_id):
        return True
    sub = await subs.get_current_for_user(user_id)
    return sub is not None and sub.is_active


@router.get("/{book_id}", response_model=BookDetailResponse)
async def get_book_detail(
    book_id: str,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    user_repo: Annotated[IUserRepository, Depends(get_user_repository)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_book_subscription_repository)],
    user_id: Annotated[str | None, Depends(get_optional_current_user)] = None,
) -> BookDetailResponse:
    """Return book detail with first 2 preview pages. Public endpoint."""
    book = await repo.get_by_id(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")

    is_purchased = False
    if user_id:
        is_purchased = await _has_full_access(user_id, user_repo, subs) or (
            await repo.is_purchased_by_user(book_id, user_id)
        )

    # Sort pages by page_number and return first 2 as preview
    sorted_pages = sorted(book.pages, key=lambda p: p.page_number)
    preview_pages = [_page_to_response(p) for p in sorted_pages[:2]]

    summary = _book_to_summary(book, is_purchased=is_purchased)
    return BookDetailResponse(**summary.model_dump(), preview_pages=preview_pages)


@router.get("/{book_id}/read", response_model=BookFullResponse)
async def read_book(
    book_id: str,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    user_id: Annotated[str, Depends(get_current_user)],
    user_repo: Annotated[IUserRepository, Depends(get_user_repository)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_book_subscription_repository)],
) -> BookFullResponse:
    """Return full book content. Daily book is free for signed-in users;
    otherwise purchase, subscription or admin is required."""
    book = await repo.get_by_id(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")

    has_access = (
        book.is_daily_book
        or await _has_full_access(user_id, user_repo, subs)
        or await repo.is_purchased_by_user(book_id, user_id)
    )
    if not has_access:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Purchase required",
        )

    sorted_pages = sorted(book.pages, key=lambda p: p.page_number)
    pages = [_page_to_response(p) for p in sorted_pages]

    summary = _book_to_summary(book)
    return BookFullResponse(**summary.model_dump(), pages=pages)


@router.post(
    "/{book_id}/report",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(report_rate_limit)],
)
async def report_book(
    book_id: str,
    body: ReportRequest,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    reports: Annotated[IBookReportRepository, Depends(get_book_report_repository)],
) -> None:
    """Problem mit einem Buch melden — ohne Konto, ohne Personenbezug."""
    if await repo.get_by_id(book_id) is None:
        raise HTTPException(status_code=404, detail="Book not found")
    await reports.add(
        BookReport(
            id=str(uuid.uuid4()),
            book_id=book_id,
            reason=body.reason,
            message=(body.message or "").strip() or None,
            created_at=datetime.now(UTC),
        )
    )
    logger.warning("Book %s reported: %s", book_id, body.reason.value)


@router.put("/{book_id}/progress", response_model=ProgressResponse)
async def update_progress(
    book_id: str,
    body: ProgressRequest,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    progress_repo: Annotated[IReadingProgressRepository, Depends(get_progress_repository)],
    user_id: Annotated[str, Depends(get_current_user)],
) -> ProgressResponse:
    """Save reading progress for authenticated user (persisted)."""
    book = await repo.get_by_id(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")

    completed = body.current_page >= book.page_count
    await progress_repo.upsert(
        ReadingProgress(
            id=str(uuid.uuid4()),
            user_id=user_id,
            book_id=book_id,
            child_profile_id=body.child_profile_id,
            current_page=body.current_page,
            completed_at=datetime.now(UTC) if completed else None,
        )
    )

    return ProgressResponse(
        book_id=book_id,
        current_page=body.current_page,
        completed=completed,
    )


@router.get("/{book_id}/progress", response_model=ProgressResponse)
async def get_progress(
    book_id: str,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    progress_repo: Annotated[IReadingProgressRepository, Depends(get_progress_repository)],
    user_id: Annotated[str, Depends(get_current_user)],
) -> ProgressResponse:
    """Get reading progress for authenticated user."""
    book = await repo.get_by_id(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")

    progress = await progress_repo.get(user_id, book_id)
    current_page = progress.current_page if progress else 0
    completed = current_page >= book.page_count if current_page > 0 else False

    return ProgressResponse(
        book_id=book_id,
        current_page=current_page,
        completed=completed,
    )
