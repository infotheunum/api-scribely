"""Store rejected rewrite title/body on theme jobs for Queue preview.

Revision ID: k7a8b9c0d1e2
Revises: j6f7a8b9c0d1
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "k7a8b9c0d1e2"
down_revision = "j6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "theme_rewrite_job",
        sa.Column("result_preview", JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("theme_rewrite_job", "result_preview")
