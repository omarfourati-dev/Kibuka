"""Käufe: eine Stripe-Zahlung = ein Kauf; Erstattung entzieht den Zugang

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 09:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0006"
down_revision: str = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "book_purchases", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "UPDATE book_purchases SET stripe_payment_intent_id = NULL "
        "WHERE stripe_payment_intent_id = ''"
    )
    # Doppelt verbuchte Zahlungen: der älteste Eintrag gilt, die übrigen bleiben
    # als Beleg erhalten, aber ohne Zahlungs-ID und ohne Zugang
    op.execute(
        """
        UPDATE book_purchases SET stripe_payment_intent_id = NULL, revoked_at = now()
        WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY stripe_payment_intent_id ORDER BY created_at, id
                ) AS position
                FROM book_purchases
                WHERE stripe_payment_intent_id IS NOT NULL
            ) AS numbered
            WHERE position > 1
        )
        """
    )
    op.create_unique_constraint(
        "uq_book_purchases_stripe_payment_intent_id",
        "book_purchases",
        ["stripe_payment_intent_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_book_purchases_stripe_payment_intent_id", "book_purchases", type_="unique"
    )
    op.drop_column("book_purchases", "revoked_at")
