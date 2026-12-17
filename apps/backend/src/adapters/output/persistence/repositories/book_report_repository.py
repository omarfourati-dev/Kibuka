from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .....core.domain.entities.book_report import BookReport, BookReportReason
from .....core.ports.output.i_book_report_repository import IBookReportRepository
from ..models import BookReportModel


class SqlBookReportRepository(IBookReportRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, report: BookReport) -> None:
        self._session.add(
            BookReportModel(
                id=report.id,
                book_id=report.book_id,
                reason=report.reason.value,
                message=report.message,
                created_at=report.created_at,
            )
        )
        await self._session.flush()

    async def list_open(self, book_ids: Sequence[str]) -> list[BookReport]:
        result = await self._session.execute(
            select(BookReportModel)
            .where(BookReportModel.book_id.in_(book_ids), BookReportModel.resolved_at.is_(None))
            .order_by(BookReportModel.created_at.desc())
        )
        return [
            BookReport(
                id=row.id,
                book_id=row.book_id,
                reason=BookReportReason(row.reason),
                message=row.message,
                created_at=row.created_at,
            )
            for row in result.scalars()
        ]

    async def dismiss(self, book_id: str) -> None:
        await self._session.execute(
            update(BookReportModel)
            .where(BookReportModel.book_id == book_id, BookReportModel.resolved_at.is_(None))
            .values(resolved_at=datetime.now(UTC))
        )
