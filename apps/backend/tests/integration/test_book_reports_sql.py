"""TDD RED: Ein misslungenes KI-Buch ließ sich weder melden noch zurückziehen."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.adapters.input.api.dependencies import get_current_user, get_user_repository
from src.adapters.input.api.rate_limit import get_rate_limit_store
from src.adapters.input.api.v1.admin import router as admin_router
from src.adapters.input.api.v1.books import router as books_router
from src.adapters.output.persistence import models as m
from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
from src.core.domain.entities.user import User, UserRole, UserStatus
from src.infrastructure.database import get_db

TABLES = [
    model.__table__
    for model in (
        m.BookModel,
        m.BookTranslationModel,
        m.BookPageModel,
        m.PageContentModel,
        m.BookPurchaseModel,
        m.BookReportModel,
    )
]


class _Users:
    def __init__(self) -> None:
        self.role = UserRole.ADMIN

    async def get_by_id(self, user_id: str) -> User:
        return User(
            id=user_id,
            email="a@example.com",
            name="A",
            role=self.role,
            status=UserStatus.ACTIVE,
        )


class _Store:
    def __init__(self) -> None:
        self.hits = 0

    async def hit(self, key: str, window_seconds: int) -> int:
        self.hits += 1
        return self.hits


@pytest.fixture
def users() -> _Users:
    return _Users()


@pytest.fixture
async def client(users: _Users) -> AsyncIterator[TestClient]:
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: m.BookModel.metadata.create_all(c, tables=TABLES))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        for book_id, daily in (("b1", True), ("b2", False)):
            session.add(
                m.BookModel(
                    id=book_id,
                    theme="animals",
                    age_range="3-5",
                    is_daily_book=daily,
                    published_at=datetime(2026, 12, 17, 6, tzinfo=UTC),
                    page_count=8,
                    price_single=2.99,
                    created_at=datetime(2026, 12, 17, 6, tzinfo=UTC),
                )
            )
            session.add(
                m.BookTranslationModel(
                    id=f"t-{book_id}", book_id=book_id, language="de", title=f"Titel {book_id}"
                )
            )
        await session.commit()

    async def _db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session
            await session.commit()

    store = _Store()
    app = FastAPI()
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(books_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_current_user] = lambda: "admin-1"
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    app.state.maker = maker
    yield TestClient(app)
    await engine.dispose()


def _report(client: TestClient, book_id: str = "b1", **body: object) -> int:
    payload = {"reason": "inappropriate", "message": "Seite 3 ist zu gruselig", **body}
    return client.post(f"/api/v1/books/{book_id}/report", json=payload).status_code


def _admin_books(client: TestClient) -> dict[str, dict[str, object]]:
    return {b["id"]: b for b in client.get("/api/v1/admin/books").json()["items"]}


def test_report_reaches_the_admin(client: TestClient) -> None:
    assert _report(client) == 204
    books = _admin_books(client)
    assert books["b1"]["title"] == "Titel b1"
    (report,) = books["b1"]["reports"]  # type: ignore[misc]
    assert report["reason"] == "inappropriate"
    assert report["message"] == "Seite 3 ist zu gruselig"
    assert books["b2"]["reports"] == []


def test_dismissed_reports_disappear(client: TestClient) -> None:
    _report(client)
    assert client.post("/api/v1/admin/books/b1/reports/dismiss").status_code == 204
    assert _admin_books(client)["b1"]["reports"] == []


@pytest.mark.parametrize("body", [{"reason": "egal"}, {"message": "x" * 1001}])
def test_invalid_reports_are_refused(client: TestClient, body: dict[str, object]) -> None:
    assert _report(client, **body) == 422


def test_unknown_book_cannot_be_reported(client: TestClient) -> None:
    assert _report(client, "gibt-es-nicht") == 404


def test_reports_are_throttled(client: TestClient) -> None:
    assert [_report(client) for _ in range(11)] == [204] * 10 + [429]


def test_withdrawn_book_is_gone_everywhere(client: TestClient) -> None:
    assert client.delete("/api/v1/admin/books/b1").status_code == 204
    assert client.get("/api/v1/books/b1").status_code == 404
    assert client.get("/api/v1/books/daily").status_code == 404
    assert set(_admin_books(client)) == {"b2"}


def test_unknown_book_cannot_be_withdrawn(client: TestClient) -> None:
    assert client.delete("/api/v1/admin/books/gibt-es-nicht").status_code == 404


def test_only_admins_see_and_withdraw_books(client: TestClient, users: _Users) -> None:
    users.role = UserRole.MEMBER
    assert client.get("/api/v1/admin/books").status_code == 403
    assert client.delete("/api/v1/admin/books/b1").status_code == 403
    assert client.post("/api/v1/admin/books/b1/reports/dismiss").status_code == 403


# --- Freigabe: Ein KI-Buch erscheint erst, wenn ein Mensch es gelesen hat -------


async def _add_draft(client: TestClient, book_id: str = "neu") -> None:
    async with client.app.state.maker() as session:  # type: ignore[attr-defined]
        created = datetime(2026, 12, 18, 6, tzinfo=UTC)
        session.add(
            m.BookModel(
                id=book_id,
                theme="animals",
                age_range="3-5",
                needs_review=True,
                is_daily_book=False,
                published_at=created,
                page_count=1,
                price_single=2.99,
                created_at=created,
                translations=[
                    m.BookTranslationModel(id=f"{book_id}-{lang}", language=lang, title=f"T {lang}")
                    for lang in ("de", "ar")
                ],
                pages=[
                    m.BookPageModel(
                        id=f"{book_id}-p1",
                        page_number=1,
                        illustration_url="https://example.com/1.webp",
                        contents=[
                            m.PageContentModel(
                                id=f"{book_id}-c-{lang}",
                                language=lang,
                                text=f"Text {lang}",
                                audio_url=f"https://example.com/{lang}.mp3",
                                word_timestamps=[],
                            )
                            for lang in ("de", "ar")
                        ],
                    )
                ],
            )
        )
        await session.commit()


async def test_draft_is_invisible_to_the_public(client: TestClient) -> None:
    await _add_draft(client)
    assert client.get("/api/v1/books/neu").status_code == 404
    assert client.get("/api/v1/books/daily").json()["id"] == "b1"
    assert "neu" not in client.get("/api/v1/books").text
    assert _report(client, "neu") == 404
    assert "neu" not in _admin_books(client)


async def test_admin_can_read_the_whole_draft(client: TestClient) -> None:
    await _add_draft(client)
    (draft,) = client.get("/api/v1/admin/books/drafts").json()["items"]
    assert draft["id"] == "neu"
    assert draft["titles"] == {"de": "T de", "ar": "T ar"}
    (page,) = draft["pages"]
    assert page["texts"] == {"de": "Text de", "ar": "Text ar"}
    assert page["audio"]["ar"] == "https://example.com/ar.mp3"
    assert page["illustration_url"] == "https://example.com/1.webp"


async def test_approved_draft_becomes_the_daily_book(client: TestClient) -> None:
    await _add_draft(client)
    assert client.post("/api/v1/admin/books/neu/approve").status_code == 204
    daily = client.get("/api/v1/books/daily").json()
    assert daily["id"] == "neu"
    # Erscheint mit der Freigabe, nicht mit der Erzeugung
    assert daily["published_at"][:10] == datetime.now(UTC).date().isoformat()
    assert _admin_books(client)["b1"]["is_daily_book"] is False
    assert client.get("/api/v1/admin/books/drafts").json()["items"] == []
    # Zweiter Klick: nichts mehr freizugeben
    assert client.post("/api/v1/admin/books/neu/approve").status_code == 404


async def test_rejected_draft_is_never_published(client: TestClient) -> None:
    await _add_draft(client)
    assert client.delete("/api/v1/admin/books/neu").status_code == 204
    assert client.get("/api/v1/admin/books/drafts").json()["items"] == []
    assert client.post("/api/v1/admin/books/neu/approve").status_code == 404
    assert client.get("/api/v1/books/daily").json()["id"] == "b1"


async def test_only_admins_review_drafts(client: TestClient, users: _Users) -> None:
    await _add_draft(client)
    users.role = UserRole.MEMBER
    assert client.get("/api/v1/admin/books/drafts").status_code == 403
    assert client.post("/api/v1/admin/books/neu/approve").status_code == 403


async def test_latest_created_book_includes_drafts(client: TestClient) -> None:
    await _add_draft(client)
    async with client.app.state.maker() as session:  # type: ignore[attr-defined]
        latest = await SqlBookRepository(session).latest_created_at()
    assert latest is not None
    assert latest.date() == datetime(2026, 12, 18, tzinfo=UTC).date()
