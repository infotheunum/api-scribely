"""Active-topics lookback = 1 hour (match hourly Trends rebuild).

Revision ID: h4d5e6f7a8b9
Revises: g2b3c4d5e6f7
Create Date: 2026-12-04
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "h4d5e6f7a8b9"
down_revision = "g2b3c4d5e6f7"
branch_labels = None
depends_on = None

KEY = "dispatch.active_topics_window_hours"
DESCRIPTION = "Lookback hours for active topics (1h = new themes each hourly rebuild)"


def _upsert(conn, key: str, value, description: str) -> None:
    conn.execute(
        sa.text(
            """
            INSERT INTO app_setting (key, value, description)
            VALUES (:key, CAST(:value AS jsonb), :description)
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value,
                description = COALESCE(EXCLUDED.description, app_setting.description)
            """
        ),
        {
            "key": key,
            "value": json.dumps(value),
            "description": description,
        },
    )


def upgrade() -> None:
    conn = op.get_bind()
    _upsert(conn, KEY, 1, DESCRIPTION)


def downgrade() -> None:
    conn = op.get_bind()
    _upsert(conn, KEY, 6, "Lookback hours for active topics")
