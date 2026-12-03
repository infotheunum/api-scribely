"""theme rewrite job llm_model + reasoning_effort

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f2a3b4c5d6e7"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "theme_rewrite_job",
        sa.Column("llm_model", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "theme_rewrite_job",
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("theme_rewrite_job", "reasoning_effort")
    op.drop_column("theme_rewrite_job", "llm_model")
