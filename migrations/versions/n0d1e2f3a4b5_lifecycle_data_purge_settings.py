"""Seed lifecycle data-purge AppSettings for Postgres cost control.

Revision ID: n0d1e2f3a4b5
Revises: m9c0d1e2f3a4
Create Date: 2026-12-16
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "n0d1e2f3a4b5"
down_revision = "m9c0d1e2f3a4"
branch_labels = None
depends_on = None

_KEYS = (
    (
        "lifecycle.data_purge_enabled",
        True,
        "Delete stale raw_item / orphan news_cluster outside retention window",
    ),
    (
        "lifecycle.raw_item_retention_days",
        7,
        "Delete raw_item rows older than N days (batch). Drafts keep their own text.",
    ),
    (
        "lifecycle.cluster_retention_days",
        7,
        "Delete news_cluster older than N days with no Draft and no queued/in_flight theme job",
    ),
    (
        "lifecycle.embedding_retention_hours",
        72,
        "Null embeddings on raw/cluster older than N hours (keep draft vectors for near-dup)",
    ),
    (
        "lifecycle.data_purge_batch_size",
        2000,
        "Max rows deleted/nulled per purge tick",
    ),
)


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
    for key, value, description in _KEYS:
        _upsert(conn, key, value, description)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _, _ in _KEYS:
        conn.execute(sa.text("DELETE FROM app_setting WHERE key = :key"), {"key": key})
