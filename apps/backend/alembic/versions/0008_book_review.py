"""Freigabe: KI-Bücher erscheinen erst, wenn ein Admin sie gelesen hat

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0008"
down_revision: str = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Bestehende Bücher sind schon veröffentlicht und bleiben sichtbar
    op.add_column(
        "books",
        sa.Column("needs_review", sa.Boolean, nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    # Ohne die Spalte wären ungelesene Entwürfe sofort öffentlich — vorher zurückziehen
    op.execute("UPDATE books SET deleted_at = now() WHERE needs_review AND deleted_at IS NULL")
    op.drop_column("books", "needs_review")
