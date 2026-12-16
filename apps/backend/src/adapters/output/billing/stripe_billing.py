from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import stripe

from ....core.ports.output.i_subscription_canceller import ISubscriptionCanceller

# Stripe-Produktsteuercode "Digital Books" — Pflicht, weil Managed Payments
# (Default bei neuen Stripe-Konten) ohne tax_code jede Session ablehnt
_TAX_CODE_DIGITAL_BOOKS = "txcd_10302000"


def period_end_of(sub: dict[str, Any]) -> datetime | None:
    """Laufzeitende eines Stripe-Abos — neuere API-Versionen führen es am Item."""
    ts = sub.get("current_period_end")
    if ts is None:
        items = (sub.get("items") or {}).get("data") or []
        ts = items[0].get("current_period_end") if items else None
    return datetime.fromtimestamp(int(ts), UTC) if ts else None


def plan_of(sub: dict[str, Any]) -> str:
    """Plan aus dem tatsächlichen Abrechnungsintervall — die Metadaten stammen
    vom Abschluss und stimmen nach einem Wechsel im Kundenportal nicht mehr."""
    items = (sub.get("items") or {}).get("data") or []
    price = (items[0].get("price") or {}) if items else {}
    interval = (price.get("recurring") or {}).get("interval")
    if interval in ("month", "year"):
        return "yearly" if interval == "year" else "monthly"
    return str((sub.get("metadata") or {}).get("plan") or "monthly")


# Geld ist (vorerst) weg; "warning_*" sind nur Rückfragen der Bank
_DISPUTE_BLOCKS = frozenset({"needs_response", "under_review", "lost"})


def _waiver_metadata(withdrawal_waiver_at: str | None) -> dict[str, str]:
    """Nachweis des Widerrufsverzichts (§ 356 Abs. 5 BGB) direkt am Kauf."""
    return {"withdrawal_waiver_at": withdrawal_waiver_at} if withdrawal_waiver_at else {}


class StripeBillingAdapter(ISubscriptionCanceller):
    """Handles Stripe API calls. Used directly in billing API routes."""

    def __init__(self, api_key: str, webhook_secret: str) -> None:
        stripe.api_key = api_key
        self._webhook_secret = webhook_secret

    def construct_webhook_event(self, payload: bytes, sig_header: str) -> Any:
        return stripe.Webhook.construct_event(payload, sig_header, self._webhook_secret)

    async def create_book_checkout(
        self,
        *,
        book_id: str,
        user_id: str,
        title: str,
        amount_cents: int,
        success_url: str,
        cancel_url: str,
        withdrawal_waiver_at: str | None = None,
    ) -> str:
        """One-time payment session for a single book; metadata drives the webhook."""
        session = await stripe.checkout.Session.create_async(
            mode="payment",
            line_items=[
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": "eur",
                        "unit_amount": amount_cents,
                        # B2C-Endpreis inkl. MwSt (PAngV)
                        "tax_behavior": "inclusive",
                        "product_data": {
                            "name": title,
                            "tax_code": _TAX_CODE_DIGITAL_BOOKS,
                        },
                    },
                }
            ],
            metadata={
                "book_id": book_id,
                "user_id": user_id,
                "amount_cents": str(amount_cents),
                **_waiver_metadata(withdrawal_waiver_at),
            },
            success_url=success_url,
            cancel_url=cancel_url,
        )
        return session.url or ""

    async def create_subscription_checkout(
        self,
        *,
        user_id: str,
        plan: str,
        amount_cents: int,
        interval: str,
        trial_days: int,
        customer_email: str,
        success_url: str,
        cancel_url: str,
        customer_id: str | None = None,
        withdrawal_waiver_at: str | None = None,
    ) -> str:
        """Abo-Checkout; Status kommt später über customer.subscription.*-Webhooks.

        Wiederkehrende Kunden laufen über ihre bestehende Stripe-Kunden-ID
        (customer) statt eines neuen Kunden per E-Mail.
        """
        customer_args: dict[str, Any] = (
            {"customer": customer_id} if customer_id else {"customer_email": customer_email}
        )
        subscription_data: dict[str, Any] = {"metadata": {"user_id": user_id, "plan": plan}}
        if trial_days > 0:
            subscription_data["trial_period_days"] = trial_days
        session = await stripe.checkout.Session.create_async(
            mode="subscription",
            **customer_args,
            line_items=[
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": "eur",
                        "unit_amount": amount_cents,
                        "recurring": {"interval": interval},
                        "tax_behavior": "inclusive",
                        "product_data": {
                            "name": f"Kibuka Abo ({'Jährlich' if plan == 'yearly' else 'Monatlich'})",
                            "tax_code": _TAX_CODE_DIGITAL_BOOKS,
                        },
                    },
                }
            ],
            # TypedDict der SDK wird dynamisch befüllt (Testphase optional)
            subscription_data=cast(Any, subscription_data),
            metadata=_waiver_metadata(withdrawal_waiver_at),
            success_url=success_url,
            cancel_url=cancel_url,
        )
        return session.url or ""

    async def retrieve_subscription(self, subscription_id: str) -> dict[str, Any] | None:
        """Maßgeblicher Abo-Stand direkt von Stripe (nicht aus dem Event)."""
        try:
            sub = await stripe.Subscription.retrieve_async(subscription_id)
        except stripe.InvalidRequestError:
            return None
        result: dict[str, Any] = sub.to_dict()
        return result

    async def payment_grants_access(self, payment_intent_id: str) -> bool | None:
        """Maßgeblicher Stand einer Zahlung: bezahlt, nicht voll erstattet, keine
        laufende oder verlorene Rückbuchung. None, wenn Stripe sie nicht kennt."""
        try:
            intent = await stripe.PaymentIntent.retrieve_async(
                payment_intent_id, expand=["latest_charge"]
            )
        except stripe.InvalidRequestError:
            return None
        data: dict[str, Any] = intent.to_dict()
        charge = data.get("latest_charge") or {}
        if data.get("status") != "succeeded" or charge.get("refunded"):
            return False
        if not charge.get("disputed"):
            return True
        # "disputed" bleibt auch nach gewonnenem Verfahren gesetzt
        disputes = await stripe.Dispute.list_async(payment_intent=payment_intent_id)
        return not any(d.status in _DISPUTE_BLOCKS for d in disputes.data)

    async def cancel_at_period_end(self, stripe_subscription_id: str) -> datetime | None:
        """Ordentliche Kündigung: Zugang bleibt bis zum Ende der bezahlten Laufzeit."""
        sub = await stripe.Subscription.modify_async(
            stripe_subscription_id, cancel_at_period_end=True
        )
        return period_end_of(sub.to_dict())

    async def create_customer_portal_session(self, customer_id: str, return_url: str) -> str:
        session = await stripe.billing_portal.Session.create_async(
            customer=customer_id,
            return_url=return_url,
        )
        return session.url
