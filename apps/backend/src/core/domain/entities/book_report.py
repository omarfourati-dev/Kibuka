from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class BookReportReason(StrEnum):
    INAPPROPRIATE = "inappropriate"  # ungeeignet für Kinder
    WRONG_LANGUAGE = "wrong_language"  # Text oder Übersetzung falsch
    BROKEN = "broken"  # Bild oder Ton kaputt
    OTHER = "other"


@dataclass(frozen=True)
class BookReport:
    """Hinweis auf ein fehlerhaftes Buch — bewusst ohne Person dahinter."""

    id: str
    book_id: str
    reason: BookReportReason
    message: str | None
    created_at: datetime
