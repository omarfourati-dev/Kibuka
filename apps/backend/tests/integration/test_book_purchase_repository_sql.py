"""Käufe: eine Stripe-Zahlung ergibt höchstens einen Kauf, Erstattung sperrt."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.adapters.output.persistence.models import BookPurchaseModel
from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
from src.core.domain.entities.purchase import BookPurchase, PurchaseType


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    table = BookPurchaseModel.__table__
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: BookPurchaseModel.metadata.create_all(c, tables=[table]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


def _purchase(purchase_id: str, intent: str | None = "pi_1") -> BookPurchase:
    return BookPurchase(
        id=purchase_id,
        user_id="u1",
        book_id="b1",
        purchase_type=PurchaseType.SINGLE,
        amount=2.99,
        stripe_payment_intent_id=intent,
    )


async def _count(session: AsyncSession) -> int:
    return (await session.execute(select(func.count(BookPurchaseModel.id)))).scalar_one()


async def test_same_payment_is_recorded_once_even_when_events_race(session: AsyncSession) -> None:
    """Die Datenbank entscheidet, nicht ein vorheriges Nachsehen."""
    repo = SqlBookRepository(session=session)
    assert await repo.record_purchase(_purchase("p1")) is True
    assert await repo.record_purchase(_purchase("p2")) is False
    await session.commit()
    assert await _count(session) == 1


async def test_purchases_without_payment_reference_do_not_collide(session: AsyncSession) -> None:
    repo = SqlBookRepository(session=session)
    assert await repo.record_purchase(_purchase("p1", "")) is True
    assert await repo.record_purchase(_purchase("p2", None)) is True
    await session.commit()
    assert await _count(session) == 2


async def test_revoked_purchase_gives_no_access_and_can_be_restored(session: AsyncSession) -> None:
    repo = SqlBookRepository(session=session)
    await repo.record_purchase(_purchase("p1"))

    assert await repo.set_purchase_revoked("pi_1", revoked=True) is True
    assert await repo.is_purchased_by_user("b1", "u1") is False
    assert await _count(session) == 1  # Kaufbeleg bleibt erhalten

    assert await repo.set_purchase_revoked("pi_1", revoked=False) is True
    assert await repo.is_purchased_by_user("b1", "u1") is True


async def test_revoking_an_unknown_payment_reports_it(session: AsyncSession) -> None:
    repo = SqlBookRepository(session=session)
    assert await repo.set_purchase_revoked("pi_unknown", revoked=True) is False
