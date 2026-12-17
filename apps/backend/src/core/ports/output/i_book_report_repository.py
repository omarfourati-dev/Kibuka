from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from ...domain.entities.book_report import BookReport


class IBookReportRepository(ABC):
    @abstractmethod
    async def add(self, report: BookReport) -> None: ...

    @abstractmethod
    async def list_open(self, book_ids: Sequence[str]) -> list[BookReport]:
        """Noch nicht erledigte Meldungen, neueste zuerst."""

    @abstractmethod
    async def dismiss(self, book_id: str) -> None:
        """Alle offenen Meldungen zum Buch als erledigt markieren."""
