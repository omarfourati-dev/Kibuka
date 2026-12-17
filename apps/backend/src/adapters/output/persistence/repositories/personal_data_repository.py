from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from .....core.ports.output.i_personal_data_repository import IPersonalDataRepository
from ..models import (
    ActivityLogModel,
    AgentRunModel,
    AgentStepModel,
    ApiKeyModel,
    BookPurchaseModel,
    BookSubscriptionModel,
    ChatMessageModel,
    ChildProfileModel,
    ContractCancellationModel,
    ConversationModel,
    NotificationModel,
    ReadingProgressModel,
    UserModel,
)

#: Ersatz für gelöschte Pflichtfelder
ERASED = "[gelöscht]"

#: Interne Felder, die dem Nutzer nichts sagen oder Geheimnisse sind
_NOT_EXPORTED = frozenset({"user_id", "space_id", "key_hash", "deleted_at"})


class SqlPersonalDataRepository(IPersonalDataRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def export(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        email = select(UserModel.email).where(UserModel.id == user_id).scalar_subquery()
        conversations = await self._rows(
            ConversationModel,
            ConversationModel.user_id == user_id,
            ConversationModel.deleted_at.is_(None),
        )
        runs = await self._rows(AgentRunModel, AgentRunModel.user_id == user_id)
        await self._nest(conversations, "messages", ChatMessageModel.conversation_id)
        await self._nest(runs, "steps", AgentStepModel.agent_run_id)
        return {
            "child_profiles": await self._rows(
                ChildProfileModel,
                ChildProfileModel.user_id == user_id,
                ChildProfileModel.deleted_at.is_(None),
            ),
            "reading_progress": await self._rows(
                ReadingProgressModel, ReadingProgressModel.user_id == user_id
            ),
            "purchases": await self._rows(BookPurchaseModel, BookPurchaseModel.user_id == user_id),
            "subscriptions": await self._rows(
                BookSubscriptionModel, BookSubscriptionModel.user_id == user_id
            ),
            # Kündigungen ohne gefundenes Abo haben keine Nutzer-ID, nur die Adresse
            "cancellations": await self._rows(
                ContractCancellationModel,
                or_(
                    ContractCancellationModel.user_id == user_id,
                    ContractCancellationModel.email == email,
                ),
            ),
            "conversations": conversations,
            "agent_runs": runs,
            "notifications": await self._rows(
                NotificationModel, NotificationModel.user_id == user_id
            ),
            "api_keys": await self._rows(
                ApiKeyModel, ApiKeyModel.user_id == user_id, ApiKeyModel.deleted_at.is_(None)
            ),
            "activity": await self._rows(ActivityLogModel, ActivityLogModel.user_id == user_id),
        }

    async def erase(self, user_id: str) -> None:
        now = datetime.now(UTC)
        conversations = select(ConversationModel.id).where(ConversationModel.user_id == user_id)
        runs = select(AgentRunModel.id).where(AgentRunModel.user_id == user_id)
        for statement in (
            update(ChildProfileModel)
            .where(ChildProfileModel.user_id == user_id)
            .values(name=ERASED, age=0, preferred_languages=[], avatar_emoji="🧒", deleted_at=now),
            update(ChatMessageModel)
            .where(ChatMessageModel.conversation_id.in_(conversations))
            .values(content=ERASED),
            update(ConversationModel)
            .where(ConversationModel.user_id == user_id)
            .values(title=ERASED, deleted_at=now),
            update(AgentStepModel)
            .where(AgentStepModel.agent_run_id.in_(runs))
            .values(content=ERASED, tool_args=None, tool_result=None),
            update(AgentRunModel)
            .where(AgentRunModel.user_id == user_id)
            .values(task=ERASED, result=None),
            update(NotificationModel)
            .where(NotificationModel.user_id == user_id)
            .values(title=ERASED, message=ERASED, action_url=None),
            update(ApiKeyModel)
            .where(ApiKeyModel.user_id == user_id)
            .values(name=ERASED, deleted_at=now),
            update(ActivityLogModel)
            .where(ActivityLogModel.user_id == user_id)
            .values(extra_metadata=None, ip_address=None, user_agent=None),
        ):
            await self._session.execute(statement, execution_options={"synchronize_session": False})

    async def _rows(self, model: Any, *where: ColumnElement[bool]) -> list[dict[str, Any]]:
        columns = [c for c in model.__table__.columns if c.name not in _NOT_EXPORTED]
        result = await self._session.execute(select(*columns).where(*where))
        return [_jsonable(row) for row in result.mappings()]

    async def _nest(
        self, parents: list[dict[str, Any]], name: str, foreign_key: InstrumentedAttribute[str]
    ) -> None:
        """Hängt Nachrichten bzw. Schritte an ihr Gespräch bzw. ihren Lauf."""
        children = await self._rows(foreign_key.class_, foreign_key.in_([p["id"] for p in parents]))
        for parent in parents:
            parent[name] = [c for c in children if c[foreign_key.key] == parent["id"]]


def _jsonable(row: Iterable[tuple[str, Any]] | Any) -> dict[str, Any]:
    return {key: _value(value) for key, value in dict(row).items()}


def _value(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    return float(value) if isinstance(value, Decimal) else value
