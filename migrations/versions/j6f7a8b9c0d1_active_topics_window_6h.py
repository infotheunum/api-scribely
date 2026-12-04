"""Active-topics lookback 6h + carry 12h (midday Trends).

Revision ID: j6f7a8b9c0d1
Revises: i5e6f7a8b9c0
Create Date: 2026-12-04
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "j6f7a8b9c0d1"
down_revision = "i5e6f7a8b9c0"
branch_labels = None
depends_on = None

WINDOW_KEY = "dispatch.active_topics_window_hours"
CARRY_KEY = "dispatch.active_topics_carry_hours"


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
    _upsert(
        conn,
        WINDOW_KEY,
        6,
        "Lookback hours for active topics (6h keeps midday Trends usable)",
    )
    _upsert(
        conn,
        CARRY_KEY,
        12,
        "Hours to carry previous ACTIVE topics when rebuild is thin",
    )


def downgrade() -> None:
    conn = op.get_bind()
    _upsert(
        conn,
        WINDOW_KEY,
        3,
        "Lookback hours for active topics (3h + carry keeps Trends continuous)",
    )
    _upsert(
        conn,
        CARRY_KEY,
        6,
        "Hours to carry previous ACTIVE topics when rebuild is thin",
    )
