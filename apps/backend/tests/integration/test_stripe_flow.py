"""Stripe-Ablauf von Ende zu Ende, ohne Netz und ohne Schlüssel.

Echt sind: Stripe-SDK, Signaturprüfung, StripeBillingAdapter, Routen und
SQL-Repositories (SQLite). Nachgebaut ist nur der Stripe-Server (FakeStripe,
auf HTTP-Ebene). Geprüft wird, was der Kunde merkt: Wird er doppelt belastet,
und kann er das Buch lesen?
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import stripe
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.adapters.input.api.dependencies import get_current_user, get_user_repository
from src.adapters.input.api.v1 import api_router
from src.adapters.input.api.v1.billing import get_billing_adapter
from src.adapters.output.billing.stripe_billing import StripeBillingAdapter
from src.adapters.output.persistence.models import (
    BookModel,
    BookPageModel,
    BookPurchaseModel,
    BookSubscriptionModel,
    BookTranslationModel,
    PageContentModel,
)
from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
from src.core.domain.entities.book import Book, BookTranslation
from src.core.domain.entities.user import User, UserRole, UserStatus
from src.core.domain.value_objects.language import AgeRange, BookTheme, Language
from src.infrastructure.config import Settings, settings
from src.infrastructure.database import get_db

WEBHOOK_SECRET = "whsec_fake_for_tests"
USER_ID = "user-1"
FUTURE = int(time.time()) + 30 * 86400

_TABLES = [
    m.__table__  # type: ignore[attr-defined]
    for m in (
        BookModel,
        BookTranslationModel,
        BookPageModel,
        PageContentModel,
        BookPurchaseModel,
        BookSubscriptionModel,
    )
]


class FakeStripe(stripe.HTTPClient):
    """Stripe-Server im Speicher: was hier steht, ist „die Wahrheit“."""

    name = "fake"

    def __init__(self) -> None:
        super().__init__()
        self.payments: dict[str, dict[str, Any]] = {}
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.disputes: dict[str, list[dict[str, Any]]] = {}
        self.sessions: list[dict[str, list[str]]] = []
        self.down = False

    def pay(self, intent: str, *, refunded: bool = False, disputed: bool = False) -> None:
        self.payments[intent] = {
            "id": intent,
            "object": "payment_intent",
            "status": "succeeded",
            "latest_charge": {
                "id": f"ch_{intent}",
                "object": "charge",
                "refunded": refunded,
                "disputed": disputed,
            },
        }

    def subscribe(self, sub_id: str, status: str, **extra: Any) -> None:
        self.subscriptions[sub_id] = {
            "id": sub_id,
            "object": "subscription",
            "status": status,
            "customer": "cus_1",
            "cancel_at_period_end": False,
            "metadata": {"user_id": USER_ID, "plan": "monthly"},
            "items": {
                "object": "list",
                "data": [
                    {
                        "id": "si_1",
                        "object": "subscription_item",
                        "current_period_end": FUTURE,
                        "price": {"object": "price", "recurring": {"interval": "month"}},
                    }
                ],
            },
            **extra,
        }

    async def request_async(
        self, method: str, url: str, headers: Any, post_data: Any = None
    ) -> tuple[bytes, int, dict[str, str]]:
        if self.down:
            return self._reply({"error": {"type": "api_error", "message": "down"}}, 500)
        parsed = urlparse(url)
        path = parsed.path.removeprefix("/v1/").split("/")
        if method == "post" and path == ["checkout", "sessions"]:
            self.sessions.append(parse_qs(post_data or ""))
            return self._reply(
                {
                    "id": "cs_1",
                    "object": "checkout.session",
                    "url": "https://checkout.stripe.com/c/cs_1",
                }
            )
        if path[0] == "payment_intents" and path[1] in self.payments:
            return self._reply(self.payments[path[1]])
        if path[0] == "disputes":
            intent = parse_qs(parsed.query)["payment_intent"][0]
            return self._reply({"object": "list", "data": self.disputes.get(intent, [])})
        if path[0] == "subscriptions" and path[1] in self.subscriptions:
            return self._reply(self.subscriptions[path[1]])
        return self._reply({"error": {"type": "invalid_request_error", "message": "gone"}}, 404)

    @staticmethod
    def _reply(body: dict[str, Any], code: int = 200) -> tuple[bytes, int, dict[str, str]]:
        return json.dumps(body).encode(), code, {}


class FakeUserRepo:
    async def get_by_id(self, user_id: str) -> User | None:
        return User(
            id=user_id,
            email="kunde@example.com",
            name="Kunde",
            role=UserRole.MEMBER,
            status=UserStatus.ACTIVE,
        )


class Shop:
    """Ein Testladen: HTTP-Client, nachgebautes Stripe und die Datenbank."""

    def __init__(
        self, http: httpx.AsyncClient, server: FakeStripe, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        self.http = http
        self.stripe = server
        self.maker = maker

    async def webhook(
        self,
        event_type: str,
        obj: dict[str, Any],
        *,
        secret: str = WEBHOOK_SECRET,
        age: int = 0,
        tamper: bool = False,
    ) -> int:
        payload = json.dumps(
            {"id": "evt_1", "object": "event", "type": event_type, "data": {"object": obj}}
        )
        ts = int(time.time()) - age
        signature = stripe.WebhookSignature._compute_signature(f"{ts}.{payload}", secret)
        if tamper:
            payload = payload.replace(USER_ID, "user-2")
        response = await self.http.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": f"t={ts},v1={signature}"},
        )
        return response.status_code

    async def paid(self, intent: str = "pi_1", **kwargs: Any) -> int:
        return await self.webhook(
            "checkout.session.completed",
            {
                "id": "cs_1",
                "object": "checkout.session",
                "mode": "payment",
                "payment_status": "paid",
                "payment_intent": intent,
                "amount_total": 299,
                "metadata": {"book_id": "book-1", "user_id": USER_ID},
            },
            **kwargs,
        )

    async def refund_event(self, intent: str = "pi_1") -> int:
        return await self.webhook(
            "charge.refunded",
            {"id": f"ch_{intent}", "object": "charge", "payment_intent": intent},
        )

    async def dispute_event(self, kind: str, status: str, intent: str = "pi_1") -> int:
        return await self.webhook(
            f"charge.dispute.{kind}",
            {"id": "dp_1", "object": "dispute", "payment_intent": intent, "status": status},
        )

    async def subscription_event(self, kind: str, sub_id: str = "sub_1") -> int:
        obj = self.stripe.subscriptions.get(sub_id, {"id": sub_id, "object": "subscription"})
        return await self.webhook(f"customer.subscription.{kind}", obj)

    async def read_status(self) -> int:
        return (await self.http.get("/api/v1/books/book-1/read")).status_code

    async def buy_book(self) -> httpx.Response:
        return await self.http.post(
            "/api/v1/billing/checkout/book",
            json={"book_id": "book-1", "withdrawal_waiver": True},
        )

    async def subscribe(self, plan: str = "monthly") -> httpx.Response:
        return await self.http.post(
            "/api/v1/billing/checkout/subscription",
            json={"plan": plan, "withdrawal_waiver": True},
        )

    async def purchases(self) -> list[BookPurchaseModel]:
        async with self.maker() as session:
            return list((await session.execute(select(BookPurchaseModel))).scalars())


@pytest.fixture
async def shop(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Shop]:
    monkeypatch.setattr(settings, "enable_billing", True)
    monkeypatch.setattr(settings, "stripe_webhook_secret", WEBHOOK_SECRET)
    server = FakeStripe()
    monkeypatch.setattr(stripe, "default_http_client", server)
    monkeypatch.setattr(stripe, "max_network_retries", 0)
    monkeypatch.setattr(stripe, "api_key", None)
    adapter = StripeBillingAdapter(api_key="sk_test_fake", webhook_secret=WEBHOOK_SECRET)

    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: BookModel.metadata.create_all(c, tables=_TABLES))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        await SqlBookRepository(session=session).save(
            Book(
                id="book-1",
                theme=BookTheme.ANIMALS,
                age_range=AgeRange.YOUNG,
                page_count=1,
                price_single=2.99,
                published_at=datetime.now(UTC),
                translations=[
                    BookTranslation(book_id="book-1", language=Language.DE, title="Der Bär")
                ],
            )
        )
        await session.commit()

    async def _db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session
            await session.commit()

    app = FastAPI()
    app.include_router(api_router)
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_billing_adapter] = lambda: adapter
    app.dependency_overrides[get_user_repository] = lambda: FakeUserRepo()
    app.dependency_overrides[get_current_user] = lambda: USER_ID
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield Shop(http, server, maker)
    await engine.dispose()


class TestSignature:
    async def test_genuine_event_unlocks_the_book(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        assert await shop.read_status() == 403
        assert await shop.paid() == 200
        assert await shop.read_status() == 200

    @pytest.mark.parametrize(
        "forgery", [{"secret": "whsec_other"}, {"tamper": True}, {"age": 3600}]
    )
    async def test_forged_altered_or_old_event_is_rejected(
        self, shop: Shop, forgery: dict[str, Any]
    ) -> None:
        shop.stripe.pay("pi_1")
        assert await shop.paid(**forgery) == 400
        assert await shop.purchases() == []


class TestBookPayment:
    async def test_repeated_event_records_one_purchase(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        assert [await shop.paid(), await shop.paid(), await shop.paid()] == [200, 200, 200]
        assert len(await shop.purchases()) == 1

    async def test_owned_book_cannot_be_paid_again(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()

        response = await shop.buy_book()

        assert response.status_code == 409
        assert shop.stripe.sessions == []

    async def test_second_real_payment_is_recorded_not_lost(self, shop: Shop) -> None:
        """Zwei offene Tabs, zweimal bezahlt: beide Zahlungen müssen auffindbar
        sein, sonst merkt niemand, dass eine erstattet werden muss."""
        shop.stripe.pay("pi_1")
        shop.stripe.pay("pi_2")
        await shop.paid("pi_1")
        await shop.paid("pi_2")

        intents = {p.stripe_payment_intent_id for p in await shop.purchases()}
        assert intents == {"pi_1", "pi_2"}

        # Erstattung der doppelten Zahlung nimmt das Buch nicht weg
        shop.stripe.pay("pi_2", refunded=True)
        await shop.refund_event("pi_2")
        assert await shop.read_status() == 200

    async def test_stripe_outage_makes_stripe_retry(self, shop: Shop) -> None:
        shop.stripe.down = True
        with pytest.raises(stripe.APIError):
            await shop.paid()
        assert await shop.purchases() == []

        shop.stripe.down = False
        shop.stripe.pay("pi_1")
        assert await shop.paid() == 200
        assert await shop.read_status() == 200


class TestRefundAndDispute:
    async def test_full_refund_locks_the_book(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()
        shop.stripe.pay("pi_1", refunded=True)

        assert await shop.refund_event() == 200
        assert await shop.refund_event() == 200  # doppelt zugestellt

        assert await shop.read_status() == 403

    async def test_partial_refund_keeps_the_book(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()
        await shop.refund_event()  # Stripe: refunded bleibt false
        assert await shop.read_status() == 200

    async def test_refund_arriving_before_the_purchase_still_wins(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1", refunded=True)
        assert await shop.refund_event() == 200
        assert await shop.paid() == 200
        assert await shop.read_status() == 403

    async def test_late_duplicate_purchase_event_does_not_undo_a_refund(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()
        shop.stripe.pay("pi_1", refunded=True)
        await shop.refund_event()
        await shop.paid()
        assert await shop.read_status() == 403

    async def test_refunded_book_can_be_bought_again(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()
        shop.stripe.pay("pi_1", refunded=True)
        await shop.refund_event()
        assert (await shop.buy_book()).status_code == 200

    async def test_dispute_locks_and_a_won_dispute_unlocks(self, shop: Shop) -> None:
        shop.stripe.pay("pi_1")
        await shop.paid()
        shop.stripe.pay("pi_1", disputed=True)
        shop.stripe.disputes["pi_1"] = [
            {"id": "dp_1", "object": "dispute", "status": "needs_response"}
        ]
        assert await shop.dispute_event("created", "needs_response") == 200
        assert await shop.read_status() == 403

        shop.stripe.disputes["pi_1"][0]["status"] = "won"
        assert await shop.dispute_event("closed", "won") == 200
        assert await shop.read_status() == 200

        # verspätete Wiederholung des ersten Ereignisses sperrt nicht erneut
        await shop.dispute_event("created", "needs_response")
        assert await shop.read_status() == 200

    async def test_foreign_charges_are_acknowledged(self, shop: Shop) -> None:
        """Z. B. die Erstattung einer Abo-Rechnung: kein Buchkauf, kein Fehler."""
        shop.stripe.pay("pi_abo", refunded=True)
        assert await shop.refund_event("pi_abo") == 200
        assert await shop.refund_event("pi_unknown") == 200


class TestSubscription:
    async def test_access_follows_the_subscription(self, shop: Shop) -> None:
        for status, readable in [
            ("trialing", 200),
            ("active", 200),
            ("past_due", 403),
            ("active", 200),
            ("canceled", 403),
        ]:
            shop.stripe.subscribe("sub_1", status)
            assert await shop.subscription_event("updated") == 200
            assert await shop.read_status() == readable, status

    async def test_old_active_event_cannot_revive_a_canceled_subscription(self, shop: Shop) -> None:
        shop.stripe.subscribe("sub_1", "active")
        old = dict(shop.stripe.subscriptions["sub_1"])
        shop.stripe.subscribe("sub_1", "canceled")
        await shop.subscription_event("deleted")
        await shop.webhook("customer.subscription.updated", old)
        assert await shop.read_status() == 403

    @pytest.mark.parametrize("status", ["past_due", "unpaid", "paused"])
    async def test_unpaid_subscription_blocks_a_second_one(self, shop: Shop, status: str) -> None:
        """Stripe bucht das offene Abo weiter ab — ein zweites hieße doppelt zahlen."""
        shop.stripe.subscribe("sub_1", status)
        await shop.subscription_event("updated")
        assert (await shop.subscribe()).status_code == 409
        assert shop.stripe.sessions == []

    async def test_missed_cancellation_event_does_not_lock_the_customer_out(
        self, shop: Shop
    ) -> None:
        """Webhook „beendet“ ging verloren: beim neuen Abschluss zählt Stripes Stand."""
        shop.stripe.subscribe("sub_1", "past_due")
        await shop.subscription_event("updated")
        shop.stripe.subscribe("sub_1", "canceled")
        assert (await shop.subscribe()).status_code == 200

    async def test_plan_changed_in_the_portal_is_shown(self, shop: Shop) -> None:
        shop.stripe.subscribe("sub_1", "active")
        items = shop.stripe.subscriptions["sub_1"]["items"]["data"]
        items[0]["price"]["recurring"]["interval"] = "year"
        await shop.subscription_event("updated")
        me = (await shop.http.get("/api/v1/billing/subscription/me")).json()
        assert me["plan"] == "yearly"

    async def test_unpaid_subscription_is_visible_to_the_customer(self, shop: Shop) -> None:
        shop.stripe.subscribe("sub_1", "past_due")
        await shop.subscription_event("updated")
        me = (await shop.http.get("/api/v1/billing/subscription/me")).json()
        assert me["payment_due"] is True
        assert me["is_active"] is False


class TestSellingSwitchedOff:
    def test_default_is_off(self) -> None:
        assert Settings.model_fields["enable_billing"].default is False

    async def test_no_checkout_is_reachable(
        self, shop: Shop, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "enable_billing", False)

        responses = [
            await shop.buy_book(),
            await shop.subscribe("monthly"),
            await shop.subscribe("yearly"),
        ]

        assert [r.status_code for r in responses] == [404, 404, 404]
        assert shop.stripe.sessions == []

    async def test_existing_customers_are_still_kept_in_sync(
        self, shop: Shop, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verkauf aus heißt nicht: Kündigungen und Erstattungen ignorieren."""
        shop.stripe.subscribe("sub_1", "active")
        await shop.subscription_event("created")
        monkeypatch.setattr(settings, "enable_billing", False)
        shop.stripe.subscribe("sub_1", "canceled")
        await shop.subscription_event("deleted")
        assert await shop.read_status() == 403
