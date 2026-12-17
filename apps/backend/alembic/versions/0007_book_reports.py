"""Meldungen zu fehlerhaften Büchern

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17 11:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "book_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("message", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_book_reports_book_id", "book_reports", ["book_id"])


def downgrade() -> None:
    op.drop_index("ix_book_reports_book_id", "book_reports")
    op.drop_table("book_reports")
