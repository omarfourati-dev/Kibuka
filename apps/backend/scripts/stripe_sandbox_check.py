"""Stripe-Ablauf gegen eine echte Stripe-Sandbox prüfen (nur Testmodus).

Die App läuft dabei im Prozess mit einer SQLite-Datenbank im Speicher. Echt sind
Stripe-Sessions, Zahlungen, Abos, Erstattungen und Ereignisse. Die Ereignisse
holt das Skript bei Stripe ab und stellt sie der App selbst zu (mit eigener
Signatur), ein öffentlich erreichbarer Webhook ist nicht nötig.

Ausführen (aus apps/backend):
    .venv/Scripts/python scripts/stripe_sandbox_check.py [--check-key]

Der Schlüssel kommt nur aus ~/.claude/dp/tokens-for-scripts.json
(stripe_test.secret_key, muss mit sk_test_ beginnen) und wird nie ausgegeben.
Abbruch, wenn in der Sandbox ein Webhook aktiv ist: Die Testkäufe würden sonst
auch beim dort eingetragenen Server ankommen.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import secrets
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import stripe

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TOKEN_FILE = Path.home() / ".claude" / "dp" / "tokens-for-scripts.json"
_SECRET = re.compile(r"\b(?:sk|rk|pk|whsec)_[^\s'\"]+")


_KINDS = {
    "sk_live_": "ein LIVE-Schlüssel",
    "rk_live_": "ein LIVE-Schlüssel",
    "pk_": "ein veröffentlichbarer Schlüssel",
    "rk_test_": "ein eingeschränkter Testschlüssel",
    "whsec_": "ein Webhook-Geheimnis",
}


class SandboxRefused(Exception):
    """Voraussetzung fehlt — es wurde nichts angelegt."""


def load_test_key(store: Path = TOKEN_FILE) -> str:
    """Nur Testschlüssel; Meldungen enthalten nie den Wert."""
    try:
        data = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SandboxRefused("Schlüsseldatei fehlt oder ist kein gültiges JSON") from None
    entry = data.get("stripe_test") if isinstance(data, dict) else None
    key = entry.get("secret_key") if isinstance(entry, dict) else None
    key = key.strip() if isinstance(key, str) else ""
    if not key:
        raise SandboxRefused("Kein Eintrag stripe_test.secret_key in der Schlüsseldatei")
    if not key.startswith("sk_test_"):
        kind = next((k for p, k in _KINDS.items() if key.startswith(p)), "unbekannt")
        raise SandboxRefused(f"stripe_test.secret_key muss mit sk_test_ beginnen, ist aber: {kind}")
    return key


def refuse_foreign_webhooks(endpoints: Iterable[tuple[str, str]]) -> None:
    active = [url for url, status in endpoints if status == "enabled"]
    if active:
        raise SandboxRefused(f"In dieser Sandbox ist ein Webhook aktiv: {', '.join(active)}")


def trust_system_certificates() -> None:
    """Virenscanner prüfen TLS mit eigenem Zertifikat, das nur Windows kennt.

    Die Prüfung bleibt an, sie nutzt nur den Zertifikatsspeicher des Systems.
    """
    try:
        import truststore
    except ImportError:
        return
    truststore.inject_into_ssl()


def safe(error: BaseException) -> str:
    """Stripe nennt in Fehlern Teile des Schlüssels — alles Verdächtige raus."""
    if isinstance(error, stripe.AuthenticationError):
        return "Stripe hat den Schlüssel abgelehnt"
    return f"{type(error).__name__}: {_SECRET.sub('***', str(error))}"[:400]


class Sandbox:
    """Die App im Prozess, dazu Helfer für die Stripe-Seite."""

    def __init__(self, key: str, http: httpx.AsyncClient, secret: str) -> None:
        self.client = stripe.StripeClient(key)
        self.http = http
        self.secret = secret
        self.user = "sandbox-user"
        self.started = int(time.time()) - 5
        self.failures = 0

    def check(self, label: str, ok: bool, detail: object = "") -> None:
        self.failures += not ok
        print(f"  {'OK    ' if ok else 'FEHLER'} {label}{f'  [{detail}]' if detail != '' else ''}")

    async def pay(self, url: str, token: str = "tok_visa") -> None:
        """Bezahlt eine Checkout-Session wie „stripe trigger“ in der Stripe-CLI."""
        found = re.search(r"cs_test_\w+", url)
        if not found:
            raise RuntimeError("Checkout-Adresse ohne Test-Session")
        path = f"/v1/payment_pages/{found.group()}"
        page = json.loads(self.client.raw_request("get", path).body)
        method = stripe.PaymentMethod.create(
            type="card",
            card={"token": token},
            billing_details={
                "name": "Test Kunde",
                "email": "sandbox@example.com",
                "address": {
                    "line1": "Teststr. 1",
                    "postal_code": "10115",
                    "city": "Berlin",
                    "country": "DE",
                },
            },
        )
        total = (page.get("total_summary") or {}).get("due", 0)
        self.client.raw_request(
            "post", f"{path}/confirm", payment_method=method.id, expected_amount=total
        )

    async def deliver(
        self, kind: str, match: Callable[[dict[str, Any]], bool], wait: int = 45
    ) -> dict[str, Any] | None:
        """Wartet auf ein echtes Ereignis und stellt es der App signiert zu."""
        deadline = time.time() + wait
        while True:
            events = stripe.Event.list(type=kind, created={"gte": self.started}, limit=50)
            for event in events.data:
                data = event.to_dict()
                if match(data["data"]["object"]):
                    await self.post(data)
                    result: dict[str, Any] = data
                    return result
            if time.time() > deadline:
                self.check(f"Ereignis {kind} kam an", False)
                return None
            await asyncio.sleep(2)

    async def post(self, event: dict[str, Any]) -> None:
        payload = json.dumps(event)
        ts = int(time.time())
        signature = stripe.WebhookSignature._compute_signature(f"{ts}.{payload}", self.secret)
        response = await self.http.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": f"t={ts},v1={signature}"},
        )
        self.check(f"Webhook {event['type']}", response.status_code == 200, response.status_code)

    async def readable(self, book: str) -> bool:
        return (await self.http.get(f"/api/v1/books/{book}/read")).status_code == 200

    async def buy(self, book: str) -> httpx.Response:
        return await self.http.post(
            "/api/v1/billing/checkout/book", json={"book_id": book, "withdrawal_waiver": True}
        )

    async def subscribe(self, plan: str) -> httpx.Response:
        return await self.http.post(
            "/api/v1/billing/checkout/subscription",
            json={"plan": plan, "withdrawal_waiver": True},
        )

    async def me(self) -> dict[str, Any]:
        result: dict[str, Any] = (await self.http.get("/api/v1/billing/subscription/me")).json()
        return result


async def book_and_refund(box: Sandbox) -> None:
    box.user = f"buyer-{uuid.uuid4().hex[:8]}"
    box.check("Buch vor dem Kauf gesperrt", not await box.readable("book-1"))
    response = await box.buy("book-1")
    box.check("Checkout-Session für das Buch", response.status_code == 200, response.status_code)
    await box.pay(response.json()["url"])
    event = await box.deliver(
        "checkout.session.completed",
        lambda o: (o.get("metadata") or {}).get("user_id") == box.user,
    )
    if event is None:
        return
    session = event["data"]["object"]
    box.check("Betrag ist 2,99 € inkl. Steuer", session["amount_total"] == 299)
    box.check("Buch nach dem Kauf lesbar", await box.readable("book-1"))
    await box.post(event)
    box.check("Doppeltes Ereignis ändert nichts", await box.readable("book-1"))
    box.check("Zweiter Kauf abgelehnt", (await box.buy("book-1")).status_code == 409)

    intent = session["payment_intent"]
    stripe.Refund.create(payment_intent=intent, amount=100)
    await box.deliver("charge.refunded", lambda o: o.get("payment_intent") == intent)
    box.check("Teilerstattung: Buch bleibt lesbar", await box.readable("book-1"))
    stripe.Refund.create(payment_intent=intent)
    await box.deliver(
        "charge.refunded", lambda o: o.get("payment_intent") == intent and bool(o.get("refunded"))
    )
    box.check("Volle Erstattung: Buch gesperrt", not await box.readable("book-1"))


async def dispute(box: Sandbox) -> None:
    box.user = f"dispute-{uuid.uuid4().hex[:8]}"
    await box.pay((await box.buy("book-1")).json()["url"], token="tok_createDispute")
    event = await box.deliver(
        "checkout.session.completed",
        lambda o: (o.get("metadata") or {}).get("user_id") == box.user,
    )
    if event is None:
        return
    intent = event["data"]["object"]["payment_intent"]
    opened = await box.deliver(
        "charge.dispute.created", lambda o: o.get("payment_intent") == intent
    )
    if opened is None:
        return
    box.check("Rückbuchung: Buch gesperrt", not await box.readable("book-1"))
    stripe.Dispute.modify(
        opened["data"]["object"]["id"],
        evidence={"uncategorized_text": "winning_evidence"},
        submit=True,
    )
    await box.deliver("charge.dispute.closed", lambda o: o.get("payment_intent") == intent, 90)
    box.check("Verfahren gewonnen: Buch wieder lesbar", await box.readable("book-1"))


async def subscription(box: Sandbox) -> None:
    box.user = f"abo-{uuid.uuid4().hex[:8]}"
    response = await box.subscribe("yearly")
    box.check("Checkout-Session für das Abo", response.status_code == 200, response.status_code)
    await box.pay(response.json()["url"])

    def mine(obj: dict[str, Any]) -> bool:
        return (obj.get("metadata") or {}).get("user_id") == box.user

    event = await box.deliver("customer.subscription.created", mine)
    if event is None:
        return
    sub_id = event["data"]["object"]["id"]
    try:
        me = await box.me()
        box.check(
            "Testphase aktiv, Jahresabo", (me["status"], me["plan"]) == ("trialing", "yearly")
        )
        box.check("Laufzeitende bekannt", bool(me["current_period_end"]))
        box.check("Abo: Buch lesbar", await box.readable("book-1"))
        box.check("Zweites Abo abgelehnt", (await box.subscribe("monthly")).status_code == 409)
        try:
            portal = await box.http.post("/api/v1/billing/portal")
            box.check("Kundenportal öffnet", portal.status_code == 200, portal.status_code)
        except stripe.InvalidRequestError as exc:
            box.check("Kundenportal öffnet", False, safe(exc))
        await cancel_by_form(box)
        sub = stripe.Subscription.retrieve(sub_id).to_dict()
        ends = bool(sub.get("cancel_at_period_end") or sub.get("cancel_at"))
        box.check("Kündigung steht bei Stripe", ends)
        await box.deliver("customer.subscription.updated", mine)
        box.check("App zeigt die Kündigung", (await box.me())["cancel_at_period_end"])
        box.check("Zugang bis Laufzeitende", await box.readable("book-1"))
    finally:
        stripe.Subscription.cancel(sub_id)
    await box.deliver("customer.subscription.deleted", mine)
    box.check("Abo beendet: Buch gesperrt", not await box.readable("book-1"))


async def failed_renewal(box: Sandbox) -> None:
    box.user = f"offen-{uuid.uuid4().hex[:8]}"
    clock = stripe.test_helpers.TestClock.create(frozen_time=int(time.time()))
    try:
        customer = stripe.Customer.create(email="sandbox@example.com", test_clock=clock.id)
        card = stripe.PaymentMethod.create(type="card", card={"token": "tok_chargeCustomerFail"})
        stripe.PaymentMethod.attach(card.id, customer=customer.id)
        product = stripe.Product.create(name="Kibuka Sandbox-Prüfung")
        sub = stripe.Subscription.create(
            customer=customer.id,
            default_payment_method=card.id,
            trial_period_days=1,
            metadata={"user_id": box.user, "plan": "monthly"},
            items=[
                {
                    "price_data": {
                        "currency": "eur",
                        "product": product.id,
                        "unit_amount": 1499,
                        "recurring": {"interval": "month"},
                    }
                }
            ],
        )
        await box.deliver("customer.subscription.created", lambda o: o.get("id") == sub.id)
        box.check("Testphase: Buch lesbar", await box.readable("book-1"))
        stripe.test_helpers.TestClock.advance(clock.id, frozen_time=int(time.time()) + 3 * 86400)
        for _ in range(60):
            if stripe.test_helpers.TestClock.retrieve(clock.id).status == "ready":
                break
            await asyncio.sleep(2)
        await box.deliver(
            "customer.subscription.updated",
            lambda o: o.get("id") == sub.id and o.get("status") == "past_due",
            90,
        )
        me = await box.me()
        box.check("Abbuchung gescheitert: Zahlung offen", bool(me["payment_due"]), me["status"])
        box.check("Zahlung offen: Buch gesperrt", not await box.readable("book-1"))
        box.check("Zahlung offen: kein zweites Abo", (await box.subscribe("monthly")).is_error)
        await cancel_by_form(box)
        canceled = stripe.Subscription.retrieve(sub.id).to_dict()
        box.check("Zahlung offen: Kündigung wirkt", bool(canceled.get("cancel_at_period_end")))
    finally:
        # löscht auch Kunde und Abo
        stripe.test_helpers.TestClock.delete(clock.id)


async def cancel_by_form(box: Sandbox) -> None:
    response = await box.http.post(
        "/api/v1/contracts/cancellation",
        json={"name": "Test Kunde", "email": "sandbox@example.com", "kind": "ordinary"},
    )
    box.check("Kündigung über /kuendigen", response.status_code == 201, response.status_code)


async def run(key: str) -> int:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from src.adapters.input.api.dependencies import get_current_user, get_user_repository
    from src.adapters.input.api.v1 import api_router
    from src.adapters.input.api.v1.billing import get_billing_adapter
    from src.adapters.input.api.v1.contracts import cancellation_rate_limit, get_email_service
    from src.adapters.output.billing.stripe_billing import StripeBillingAdapter
    from src.adapters.output.persistence import models as m
    from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
    from src.core.domain.entities.book import Book, BookTranslation
    from src.core.domain.entities.user import User, UserRole, UserStatus
    from src.core.domain.value_objects.language import AgeRange, BookTheme, Language
    from src.infrastructure.config import settings
    from src.infrastructure.database import get_db

    secret = f"whsec_{secrets.token_hex(16)}"
    settings.enable_billing = True  # nur in diesem Prozess
    settings.stripe_webhook_secret = secret
    adapter = StripeBillingAdapter(api_key=key, webhook_secret=secret)

    if stripe.Balance.retrieve().livemode:
        raise SandboxRefused("Das ist kein Testmodus")
    endpoints = stripe.WebhookEndpoint.list(limit=100).data
    refuse_foreign_webhooks([(e.url, e.status) for e in endpoints])

    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    tables: list[Any] = [
        model.__table__
        for model in (
            m.BookModel,
            m.BookTranslationModel,
            m.BookPageModel,
            m.PageContentModel,
            m.BookPurchaseModel,
            m.BookSubscriptionModel,
            m.ContractCancellationModel,
        )
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: m.BookModel.metadata.create_all(c, tables=tables))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        title = BookTranslation(book_id="book-1", language=Language.DE, title="Sandbox-Buch")
        await SqlBookRepository(session=session).save(
            Book(
                id="book-1",
                theme=BookTheme.ANIMALS,
                age_range=AgeRange.YOUNG,
                page_count=1,
                price_single=2.99,
                published_at=datetime.now(UTC),
                translations=[title],
            )
        )
        await session.commit()

    async def db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session
            await session.commit()

    class Users:
        async def get_by_id(self, user_id: str) -> User:
            return User(
                id=user_id,
                email="sandbox@example.com",
                name="Test Kunde",
                role=UserRole.MEMBER,
                status=UserStatus.ACTIVE,
            )

        async def get_by_email(self, email: str) -> User:
            return await self.get_by_id(box.user)

    class NoMail:
        async def send(self, **_: object) -> None:
            return None

    app = FastAPI()
    app.include_router(api_router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        box = Sandbox(key, http, secret)
        app.dependency_overrides = {
            get_db: db,
            get_billing_adapter: lambda: adapter,
            get_user_repository: lambda: Users(),
            get_current_user: lambda: box.user,
            get_email_service: lambda: NoMail(),
            cancellation_rate_limit: lambda: None,
        }
        for name, scenario in (
            ("Einzelkauf und Erstattung", book_and_refund),
            ("Rückbuchung", dispute),
            ("Abo, Portal und Kündigung", subscription),
            ("Gescheiterte Abbuchung", failed_renewal),
        ):
            print(f"\n{name}")
            try:
                await scenario(box)
            except Exception as exc:
                box.check("Ablauf ohne Ausnahme", False, safe(exc))
    await engine.dispose()
    print(f"\n{'Alles in Ordnung' if not box.failures else f'{box.failures} Fehler'}")
    return min(box.failures, 1)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description="Stripe-Ablauf in der Sandbox prüfen")
    parser.add_argument("--check-key", action="store_true", help="nur prüfen, ob er hinterlegt ist")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    trust_system_certificates()
    try:
        key = load_test_key()
        if args.check_key:
            print("Testschlüssel ist hinterlegt")
            return 0
        return asyncio.run(run(key))
    except SandboxRefused as exc:
        print(f"ABBRUCH: {exc}")
    except Exception as exc:
        print(f"ABBRUCH: {safe(exc)}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
