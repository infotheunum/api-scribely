"""Add per-locale reading_time_min on draft for Export / Unum Article.

Revision ID: l8b9c0d1e2f3
Revises: k7a8b9c0d1e2
Create Date: 2026-12-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "l8b9c0d1e2f3"
down_revision = "k7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "draft",
        sa.Column("reading_time_min_en", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "draft",
        sa.Column("reading_time_min_ru", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("draft", "reading_time_min_ru")
    op.drop_column("draft", "reading_time_min_en")
