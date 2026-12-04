"""Active-topics continuous list: 3h lookback + carry settings.

Revision ID: i5e6f7a8b9c0
Revises: h4d5e6f7a8b9
Create Date: 2026-12-04
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "i5e6f7a8b9c0"
down_revision = "h4d5e6f7a8b9"
branch_labels = None
depends_on = None

WINDOW_KEY = "dispatch.active_topics_window_hours"
CARRY_KEY = "dispatch.active_topics_carry_hours"
FLOOR_KEY = "dispatch.active_topics_list_floor"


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
        3,
        "Lookback hours for active topics (3h + carry keeps Trends continuous)",
    )
    _upsert(
        conn,
        CARRY_KEY,
        6,
        "Hours to carry previous ACTIVE topics when rebuild is thin",
    )
    _upsert(
        conn,
        FLOOR_KEY,
        8,
        "Minimum Trends cards after rebuild (carry fills the gap)",
    )


def downgrade() -> None:
    conn = op.get_bind()
    _upsert(
        conn,
        WINDOW_KEY,
        1,
        "Lookback hours for active topics (1h = new themes each hourly rebuild)",
    )
    conn.execute(sa.text("DELETE FROM app_setting WHERE key = :key"), {"key": CARRY_KEY})
    conn.execute(sa.text("DELETE FROM app_setting WHERE key = :key"), {"key": FLOOR_KEY})
