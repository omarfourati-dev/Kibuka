from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, Literal

import stripe
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.adapters.input.api.dependencies import get_current_user, get_user_repository
from src.adapters.output.billing.stripe_billing import (
    StripeBillingAdapter,
    period_end_of,
    plan_of,
)
from src.adapters.output.persistence.repositories.book_repository import SqlBookRepository
from src.adapters.output.persistence.repositories.book_subscription_repository import (
    SqlBookSubscriptionRepository,
)
from src.core.domain.entities.purchase import (
    BookPurchase,
    BookSubscription,
    BookSubscriptionStatus,
    PurchaseType,
)
from src.core.ports.output.i_book_repository import IBookRepository
from src.core.ports.output.i_book_subscription_repository import IBookSubscriptionRepository
from src.core.ports.output.i_user_repository import IUserRepository
from src.infrastructure.config import settings
from src.infrastructure.database import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["billing"])


@cache
def get_billing_adapter() -> StripeBillingAdapter:
    """Shared Stripe adapter; tests override this dependency."""
    return StripeBillingAdapter(
        api_key=settings.stripe_secret_key,
        webhook_secret=settings.stripe_webhook_secret,
    )


async def get_billing_book_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IBookRepository:
    """Real SQL wiring; tests replace this via dependency override."""
    return SqlBookRepository(session=session)


async def get_subscription_repository(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IBookSubscriptionRepository:
    """Real SQL wiring; tests replace this via dependency override."""
    return SqlBookSubscriptionRepository(session=session)


def _require_billing_enabled() -> None:
    if not settings.enable_billing:
        raise HTTPException(status_code=404, detail="Feature not available")


class BookCheckoutRequest(BaseModel):
    book_id: str
    # Zustimmung zum sofortigen Beginn + Kenntnis vom Verlust des
    # Widerrufsrechts (§ 356 Abs. 5 BGB) — Häkchen vor dem Kauf
    withdrawal_waiver: bool = False


class SubscriptionCheckoutRequest(BaseModel):
    plan: Literal["monthly", "yearly"]
    withdrawal_waiver: bool = False


def _require_withdrawal_waiver(accepted: bool) -> str:
    """Zeitpunkt der Zustimmung (ISO, UTC) — geht als Nachweis zu Stripe."""
    if not accepted:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Withdrawal waiver required",
        )
    return datetime.now(UTC).isoformat()


class SubscriptionStatusResponse(BaseModel):
    status: str
    plan: str | None = None
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False
    is_active: bool = False
    # Zahlung offen: kein Zugang, aber der Vertrag läuft — Kunde muss ins Portal
    payment_due: bool = False


_SUBSCRIPTION_EVENTS = (
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
)


# Alles, was den Zugang zu einem Einzelkauf ändern kann
_PAYMENT_EVENTS = (
    "charge.refunded",
    "charge.dispute.created",
    "charge.dispute.closed",
)


def _event_object(event: Any) -> dict[str, Any]:
    """Echte Events liefern ein StripeObject, KEIN dict — .get() darauf wirft
    AttributeError ("'get' is a dict method"). Live-Bug 22.10."""
    raw = event["data"]["object"]
    return raw.to_dict() if hasattr(raw, "to_dict") else dict(raw)


def _plan_terms(plan: str) -> tuple[int, str]:
    """(Betrag in Cent, Stripe-Intervall) — Preise sind Endpreise inkl. MwSt."""
    if plan == "yearly":
        return round(settings.subscription_price_yearly_eur * 100), "year"
    return round(settings.subscription_price_monthly_eur * 100), "month"


def _stripe_status(raw: str) -> BookSubscriptionStatus:
    try:
        return BookSubscriptionStatus(raw)
    except ValueError:
        # Unbekannter Zustand gewährt niemals Zugang
        return BookSubscriptionStatus.INCOMPLETE


async def _apply_subscription_event(
    sub: dict[str, Any], event_type: str, subs: IBookSubscriptionRepository
) -> None:
    metadata = sub.get("metadata") or {}
    user_id = metadata.get("user_id")
    stripe_id = sub.get("id")
    if not user_id or not stripe_id:
        logger.warning("Subscription event without user metadata — ignored")
        return
    status_value = (
        BookSubscriptionStatus.CANCELED
        if event_type == "customer.subscription.deleted"
        else _stripe_status(str(sub.get("status") or ""))
    )
    await subs.upsert_by_stripe_id(
        BookSubscription(
            id=str(uuid.uuid4()),
            user_id=user_id,
            plan=plan_of(sub),
            status=status_value,
            stripe_subscription_id=str(stripe_id),
            stripe_customer_id=str(sub.get("customer") or "") or None,
            current_period_end=period_end_of(sub),
            cancel_at_period_end=bool(sub.get("cancel_at_period_end")),
        )
    )
    logger.info("Subscription %s for user %s is now %s", stripe_id, user_id, status_value)


async def _apply_book_payment(
    session_obj: dict[str, Any], repo: IBookRepository, billing: StripeBillingAdapter
) -> None:
    """Bezahlte Checkout-Session verbuchen."""
    metadata = session_obj.get("metadata") or {}
    book_id = metadata.get("book_id")
    user_id = metadata.get("user_id")
    if not book_id or not user_id:
        logger.warning("Paid checkout session without book/user metadata")
        return
    intent = str(session_obj.get("payment_intent") or "")
    already_owned = await repo.is_purchased_by_user(book_id, user_id)
    if already_owned and not intent:
        return  # ohne Zahlungs-ID ist nur so erkennbar, dass es eine Wiederholung ist
    # Die Erstattung kann vor diesem Event eingetroffen sein — Stripes Stand zählt
    valid = await billing.payment_grants_access(intent) if intent else True
    recorded = await repo.record_purchase(
        BookPurchase(
            id=str(uuid.uuid4()),
            user_id=user_id,
            book_id=book_id,
            purchase_type=PurchaseType.SINGLE,
            # Betrag aus der Session selbst, nicht aus Metadaten
            amount=int(session_obj.get("amount_total") or 0) / 100,
            stripe_payment_intent_id=intent or None,
            revoked_at=datetime.now(UTC) if valid is False else None,
        )
    )
    if not recorded:
        return  # Stripe liefert Events mehrfach aus
    logger.info("Recorded purchase of book %s for user %s", book_id, user_id)
    if already_owned:
        logger.error("Book %s paid twice by user %s — refund %s", book_id, user_id, intent)


async def _apply_payment_change(
    payment: dict[str, Any], repo: IBookRepository, billing: StripeBillingAdapter
) -> None:
    """Erstattung/Rückbuchung: Zugang nach Stripes aktuellem Stand setzen."""
    intent = str(payment.get("payment_intent") or "")
    valid = await billing.payment_grants_access(intent) if intent else None
    if valid is None:
        logger.warning("Payment change without a retrievable payment — ignored")
        return
    if await repo.set_purchase_revoked(intent, revoked=not valid):
        logger.info("Payment %s: book access is now %s", intent, valid)
    else:
        # Abo-Rechnung oder Kauf noch nicht verbucht (dann greift die Prüfung dort)
        logger.warning("Payment %s changed, but belongs to no book purchase", intent)


@router.post("/checkout/book")
async def create_book_checkout(
    body: BookCheckoutRequest,
    user_id: Annotated[str, Depends(get_current_user)],
    repo: Annotated[IBookRepository, Depends(get_billing_book_repository)],
    billing: Annotated[StripeBillingAdapter, Depends(get_billing_adapter)],
) -> Any:
    """Create a Stripe payment session for a single book."""
    _require_billing_enabled()
    waiver_at = _require_withdrawal_waiver(body.withdrawal_waiver)

    book = await repo.get_by_id(body.book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    if await repo.is_purchased_by_user(book.id, user_id):
        raise HTTPException(status_code=409, detail="Book already purchased")

    title = next(
        (t.title for t in book.translations if t.language.value == "de"),
        body.book_id,
    )
    amount_cents = round(book.price_single * 100)
    if amount_cents <= 0:
        # Gratis-Bücher (z.B. Tagesbuch) haben keinen Checkout
        raise HTTPException(status_code=400, detail="Book is free")

    # Redirect-Ziele werden bewusst serverseitig gebaut (kein Open Redirect)
    url = await billing.create_book_checkout(
        book_id=book.id,
        user_id=user_id,
        title=title,
        amount_cents=amount_cents,
        success_url=f"{settings.app_url}/books/{book.id}?checkout=success",
        cancel_url=f"{settings.app_url}/books/{book.id}?checkout=cancel",
        withdrawal_waiver_at=waiver_at,
    )
    return {"url": url}


@router.post("/webhook")
async def stripe_webhook(
    request: Request,
    repo: Annotated[IBookRepository, Depends(get_billing_book_repository)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_subscription_repository)],
    billing: Annotated[StripeBillingAdapter, Depends(get_billing_adapter)],
    stripe_signature: Annotated[str | None, Header(alias="stripe-signature")] = None,
) -> Any:
    """Stripe webhook — signature-verified; records book purchases, follows
    refunds/disputes and keeps subscription state in sync."""
    # Fail closed: ohne konfiguriertes Secret ist keine Verifikation möglich
    if not settings.stripe_webhook_secret:
        raise HTTPException(status_code=404, detail="Feature not available")

    payload = await request.body()
    try:
        event = stripe.Webhook.construct_event(
            payload, stripe_signature or "", settings.stripe_webhook_secret
        )
    except (stripe.SignatureVerificationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid signature"
        ) from exc

    if event["type"] in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        session_obj = _event_object(event)
        # Zugriff nur bei bestätigter Zahlung — "completed" kann unpaid sein
        # (verzögerte Zahlarten), dann folgt später async_payment_succeeded
        if session_obj.get("mode") == "subscription":
            # Abo-Zustand kommt über customer.subscription.* — hier nichts tun
            return {"received": True}
        if session_obj.get("payment_status") != "paid":
            logger.info("Checkout session not paid yet — no grant")
            return {"received": True}
        await _apply_book_payment(session_obj, repo, billing)

    elif event["type"] in _PAYMENT_EVENTS:
        await _apply_payment_change(_event_object(event), repo, billing)

    elif event["type"] in _SUBSCRIPTION_EVENTS:
        stripe_id = _event_object(event).get("id")
        # Events können verspätet/doppelt/in falscher Reihenfolge kommen —
        # deshalb den maßgeblichen Stand bei Stripe nachschlagen statt dem
        # Event-Inhalt zu glauben (Security-Review 22.10.)
        truth = await billing.retrieve_subscription(str(stripe_id)) if stripe_id else None
        if truth is None:
            logger.warning("Subscription %s not retrievable from Stripe — ignored", stripe_id)
        else:
            await _apply_subscription_event(truth, str(event["type"]), subs)

    return {"received": True}


@router.post("/checkout/subscription")
async def create_subscription_checkout(
    body: SubscriptionCheckoutRequest,
    user_id: Annotated[str, Depends(get_current_user)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_subscription_repository)],
    users: Annotated[IUserRepository, Depends(get_user_repository)],
    billing: Annotated[StripeBillingAdapter, Depends(get_billing_adapter)],
) -> Any:
    """Stripe-Checkout für Monats-/Jahresabo mit Testphase."""
    _require_billing_enabled()
    waiver_at = _require_withdrawal_waiver(body.withdrawal_waiver)

    current = await subs.get_current_for_user(user_id)
    if (
        current is not None
        and current.stripe_subscription_id
        and current.is_billable
        and not current.is_active
    ):
        # Lokal offen oder abgelaufen — vielleicht ging nur ein Webhook verloren
        truth = await billing.retrieve_subscription(current.stripe_subscription_id)
        if truth is not None:
            await _apply_subscription_event(truth, "customer.subscription.updated", subs)
            current = await subs.get_current_for_user(user_id)
    if current is not None and (current.is_active or current.is_payment_due):
        # Bei offener Zahlung bucht Stripe das alte Abo weiter ab — ein zweites
        # würde doppelt kosten. Der Kunde ändert die Zahlung im Kundenportal.
        raise HTTPException(status_code=409, detail="Subscription already active")
    # Testphase nur beim allerersten Abo (Security-Review 22.10.) —
    # wiederkehrende Kunden laufen über ihre bestehende Stripe-Kunden-ID
    is_returning = current is not None
    trial_days = 0 if is_returning else settings.subscription_trial_days
    customer_id = current.stripe_customer_id if current is not None else None

    user = await users.get_by_id(user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Authentication required")

    amount_cents, interval = _plan_terms(body.plan)
    url = await billing.create_subscription_checkout(
        user_id=user_id,
        plan=body.plan,
        amount_cents=amount_cents,
        interval=interval,
        trial_days=trial_days,
        customer_email=user.email,
        customer_id=customer_id,
        success_url=f"{settings.app_url}/profile?subscription=success",
        cancel_url=f"{settings.app_url}/pricing?subscription=cancel",
        withdrawal_waiver_at=waiver_at,
    )
    return {"url": url}


class BillingConfigResponse(BaseModel):
    enabled: bool


@router.get("/config", response_model=BillingConfigResponse)
async def get_billing_config(response: Response) -> BillingConfigResponse:
    """Öffentlich: kann man gerade überhaupt kaufen/abonnieren? Das Frontend
    zeigt das Abo-Band nur dann. Bewusst nur der Schalter, keine Preis-IDs."""
    response.headers["Cache-Control"] = "public, max-age=300"
    return BillingConfigResponse(enabled=settings.enable_billing)


@router.get("/subscription/me", response_model=SubscriptionStatusResponse)
async def get_my_subscription(
    user_id: Annotated[str, Depends(get_current_user)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_subscription_repository)],
) -> SubscriptionStatusResponse:
    sub = await subs.get_current_for_user(user_id)
    if sub is None:
        return SubscriptionStatusResponse(status="none")
    return SubscriptionStatusResponse(
        status=sub.status.value,
        plan=sub.plan,
        current_period_end=sub.current_period_end,
        cancel_at_period_end=sub.cancel_at_period_end,
        is_active=sub.is_active,
        payment_due=sub.is_payment_due,
    )


@router.post("/portal")
async def create_portal(
    user_id: Annotated[str, Depends(get_current_user)],
    subs: Annotated[IBookSubscriptionRepository, Depends(get_subscription_repository)],
    billing: Annotated[StripeBillingAdapter, Depends(get_billing_adapter)],
) -> Any:
    """Stripe-Kundenportal (Kündigen, Zahlungsmittel) — Rücksprung serverseitig."""
    _require_billing_enabled()
    sub = await subs.get_current_for_user(user_id)
    if sub is None or not sub.stripe_customer_id:
        raise HTTPException(status_code=404, detail="No subscription")
    url = await billing.create_customer_portal_session(
        sub.stripe_customer_id, f"{settings.app_url}/profile"
    )
    return {"url": url}
