"""Active topics: allow 1 material / 1 source (≥1000 chars still required).

Revision ID: m9c0d1e2f3a4
Revises: l8b9c0d1e2f3
Create Date: 2026-12-07
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "m9c0d1e2f3a4"
down_revision = "l8b9c0d1e2f3"
branch_labels = None
depends_on = None

MATERIALS_KEY = "dispatch.active_topics_min_materials"
SOURCES_KEY = "dispatch.active_topics_min_sources"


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
        MATERIALS_KEY,
        1,
        "Min materials per active topic (1 + ≥1000 body chars is enough)",
    )
    _upsert(
        conn,
        SOURCES_KEY,
        1,
        "Min distinct sources per active topic (single outlet OK)",
    )


def downgrade() -> None:
    conn = op.get_bind()
    _upsert(conn, MATERIALS_KEY, 3, "Min materials per active topic")
    _upsert(conn, SOURCES_KEY, 2, "Min distinct sources per active topic")
