"""DSGVO Art. 15/17/20: Auskunft enthält alles, Löschung entfernt alles Persönliche.

Käufe und Kündigungen bleiben (Aufbewahrungspflicht, Nachweis) — sie hängen
danach nur noch an einem anonymisierten Konto.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.adapters.output.persistence import models as m
from src.adapters.output.persistence.repositories.personal_data_repository import (
    SqlPersonalDataRepository,
)

NOW = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
MODELS = (
    m.UserModel,
    m.BookModel,
    m.ChildProfileModel,
    m.ReadingProgressModel,
    m.BookPurchaseModel,
    m.BookSubscriptionModel,
    m.ContractCancellationModel,
    m.ConversationModel,
    m.ChatMessageModel,
    m.AgentRunModel,
    m.AgentStepModel,
    m.NotificationModel,
    m.ApiKeyModel,
    m.ActivityLogModel,
)


def _rows(uid: str) -> list[object]:
    """Alle Datenarten eines Nutzers; persönliche Werte tragen „geheim-<uid>“."""
    s = f"geheim-{uid}"
    stamps = {"created_at": NOW, "updated_at": NOW}
    return [
        m.ChildProfileModel(
            id=f"child-{uid}", user_id=uid, name=s, age=6, avatar_emoji="🦊", created_at=NOW
        ),
        m.ReadingProgressModel(
            id=f"progress-{uid}",
            user_id=uid,
            book_id="book-1",
            child_profile_id=f"child-{uid}",
            current_page=3,
            last_read_at=NOW,
        ),
        m.BookPurchaseModel(
            id=f"purchase-{uid}",
            user_id=uid,
            book_id="book-1",
            purchase_type="single",
            amount=2.99,
            currency="EUR",
            created_at=NOW,
        ),
        m.BookSubscriptionModel(
            id=f"sub-{uid}", user_id=uid, plan="monthly", status="canceled", **stamps
        ),
        m.ContractCancellationModel(
            id=f"cancel-{uid}",
            name="Name",
            email=f"{uid}@example.com",
            kind="ordinary",
            received_at=NOW,
            outcome="scheduled",
            user_id=uid,
        ),
        m.ConversationModel(id=f"conv-{uid}", space_id="s", user_id=uid, title=s, **stamps),
        m.ChatMessageModel(
            id=f"msg-{uid}", conversation_id=f"conv-{uid}", role="user", content=s, created_at=NOW
        ),
        m.AgentRunModel(id=f"run-{uid}", space_id="s", user_id=uid, task=s, result=s, **stamps),
        m.AgentStepModel(
            id=f"step-{uid}",
            agent_run_id=f"run-{uid}",
            step_type="act",
            content=s,
            tool_args={"q": s},
            tool_result=s,
            created_at=NOW,
        ),
        m.NotificationModel(
            id=f"note-{uid}", user_id=uid, type="info", title=s, message=s, created_at=NOW
        ),
        m.ApiKeyModel(
            id=f"key-{uid}",
            user_id=uid,
            space_id="s",
            name=s,
            key_hash=f"hash-{uid}",
            prefix="kb",
            **stamps,
        ),
        m.ActivityLogModel(
            id=f"log-{uid}",
            space_id="s",
            user_id=uid,
            action="login",
            resource_type="user",
            resource_id=uid,
            extra_metadata={"note": s},
            ip_address="203.0.113.7",
            user_agent=s,
            created_at=NOW,
        ),
    ]


@pytest.fixture
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    tables = [model.__table__ for model in MODELS]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: m.UserModel.metadata.create_all(c, tables=tables))
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as session:
        session.add_all([*_rows("u1"), *_rows("u2")])
        await session.commit()
    yield session_maker
    await engine.dispose()


async def _dump(maker: async_sessionmaker[AsyncSession]) -> str:
    async with maker() as session:
        parts = []
        for model in MODELS:
            rows = (await session.execute(sa.select(model.__table__))).mappings().all()
            parts.extend(str(dict(r)) for r in rows)
        return "\n".join(parts)


async def test_erase_removes_every_personal_text_of_this_user_only(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    async with maker() as session:
        await SqlPersonalDataRepository(session).erase("u1")
        await session.commit()

    dump = await _dump(maker)
    assert "geheim-u1" not in dump
    assert "geheim-u2" in dump
    assert dump.count("203.0.113.7") == 1  # nur noch die von u2


async def test_erase_hides_profiles_and_keys_but_keeps_receipts(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    async with maker() as session:
        await SqlPersonalDataRepository(session).erase("u1")
        await session.commit()
    async with maker() as session:
        child = await session.get(m.ChildProfileModel, "child-u1")
        key = await session.get(m.ApiKeyModel, "key-u1")
        assert child is not None and child.deleted_at is not None
        assert key is not None and key.deleted_at is not None
        # Belege: Kauf und Kündigung bleiben unverändert
        assert await session.get(m.BookPurchaseModel, "purchase-u1") is not None
        cancellation = await session.get(m.ContractCancellationModel, "cancel-u1")
        assert cancellation is not None and cancellation.email == "u1@example.com"


async def test_export_contains_every_kind_of_data_and_nothing_of_others(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    async with maker() as session:
        data = await SqlPersonalDataRepository(session).export("u1")

    assert set(data) == {
        "child_profiles",
        "reading_progress",
        "purchases",
        "subscriptions",
        "cancellations",
        "conversations",
        "agent_runs",
        "notifications",
        "api_keys",
        "activity",
    }
    assert all(len(rows) == 1 for rows in data.values())
    assert data["child_profiles"][0]["name"] == "geheim-u1"
    assert data["conversations"][0]["messages"][0]["content"] == "geheim-u1"
    assert data["agent_runs"][0]["steps"][0]["content"] == "geheim-u1"
    text = json.dumps(data)  # muss als JSON auslieferbar sein
    assert "u2" not in text
    assert "hash-u1" not in text  # kein Schlüssel-Hash im Export


async def test_export_leaves_out_deleted_profiles(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    async with maker() as session:
        await SqlPersonalDataRepository(session).erase("u1")
        data = await SqlPersonalDataRepository(session).export("u1")
    assert data["child_profiles"] == []


async def test_export_never_matches_cancellations_by_unverified_email(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """Adressen werden bei der Registrierung nicht geprüft: Wer sich mit einer
    fremden anmeldet, darf deren Kündigung nicht sehen."""
    async with maker() as session:
        session.add(
            m.UserModel(
                id="u3",
                email="opfer@example.com",
                name="Fremd",
                role="member",
                status="active",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            m.ContractCancellationModel(
                id="cancel-opfer",
                name="Echter Name",
                email="opfer@example.com",
                kind="ordinary",
                received_at=NOW,
                outcome="no_active_contract",
                user_id=None,
            )
        )
        await session.commit()
        data = await SqlPersonalDataRepository(session).export("u3")
    assert data["cancellations"] == []
