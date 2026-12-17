from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from ...domain.entities.book import Book
from ...domain.entities.purchase import BookPurchase
from ...domain.value_objects.language import AgeRange, BookTheme, Language


class IBookRepository(ABC):
    """Alle Abfragen liefern nur veröffentlichte Bücher — Entwürfe nur ``list_drafts``."""

    @abstractmethod
    async def get_by_id(self, book_id: str) -> Book | None: ...

    @abstractmethod
    async def get_daily_book(self) -> Book | None: ...

    @abstractmethod
    async def list_books(
        self,
        language: Language | None = None,
        age_range: AgeRange | None = None,
        theme: BookTheme | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Book], int]: ...

    @abstractmethod
    async def save(self, book: Book) -> Book: ...

    @abstractmethod
    async def set_daily_book(self, book_id: str) -> None: ...

    @abstractmethod
    async def list_drafts(self) -> list[Book]:
        """Bücher, die auf Freigabe warten, ältestes zuerst, mit allen Seiten."""

    @abstractmethod
    async def approve(self, book_id: str) -> bool:
        """Entwurf jetzt als Buch des Tages veröffentlichen. False, wenn keiner wartet."""

    @abstractmethod
    async def latest_created_at(self) -> datetime | None:
        """Wann entstand das neueste Buch, Entwürfe eingeschlossen?"""

    @abstractmethod
    async def withdraw(self, book_id: str) -> bool:
        """Buch zurückziehen (Soft Delete). False, wenn es nicht (mehr) existiert."""

    @abstractmethod
    async def is_purchased_by_user(self, book_id: str, user_id: str) -> bool:
        """Gültiger Kauf vorhanden? Erstattete Käufe zählen nicht."""

    @abstractmethod
    async def record_purchase(self, purchase: BookPurchase) -> bool:
        """False, wenn diese Stripe-Zahlung schon verbucht ist."""

    @abstractmethod
    async def set_purchase_revoked(self, payment_intent_id: str, *, revoked: bool) -> bool:
        """Zugang entziehen/zurückgeben. False, wenn zur Zahlung kein Kauf existiert."""
