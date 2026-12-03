"""active topic manual dispatch tables + draft generation_mode

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e1f2a3b4c5d6"
down_revision = "d0e1f2a3b4c5"
branch_labels = None
depends_on = None


def _upsert(conn, key: str, value, description: str) -> None:
    conn.execute(
        sa.text(
            """
            INSERT INTO app_setting (key, value, description)
            VALUES (:key, CAST(:value AS jsonb), :description)
            ON CONFLICT (key) DO UPDATE SET
              value = EXCLUDED.value,
              description = EXCLUDED.description,
              updated_at = now()
            """
        ),
        {"key": key, "value": json.dumps(value), "description": description},
    )


def upgrade() -> None:
    op.add_column(
        "draft",
        sa.Column(
            "generation_mode",
            sa.String(length=16),
            nullable=False,
            server_default="auto",
        ),
    )
    op.add_column(
        "draft",
        sa.Column(
            "generation_meta",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    op.create_table(
        "active_topic_snapshot",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_hours", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("material_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "headlines",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "member_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_active_topic_snapshot_status_built",
        "active_topic_snapshot",
        ["status", "built_at"],
    )

    op.create_table(
        "theme_rewrite_job",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "active_topic_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("active_topic_snapshot.id"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("angle", sa.Text(), nullable=True),
        sa.Column("queued_by", sa.String(length=255), nullable=True),
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "cluster_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("news_cluster.id"),
            nullable=True,
        ),
        sa.Column(
            "draft_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("draft.id"),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_theme_rewrite_job_status_queued",
        "theme_rewrite_job",
        ["status", "queued_at"],
    )

    conn = op.get_bind()
    _upsert(conn, "dispatch.mode", "auto", "Rewrite mutex: auto | manual")
    _upsert(conn, "dispatch.active_topics_window_hours", 6, "Lookback hours for active topics")
    _upsert(conn, "dispatch.active_topics_min_materials", 3, "Min materials per active topic")
    _upsert(conn, "dispatch.active_topics_min_sources", 2, "Min distinct sources per active topic")
    _upsert(
        conn,
        "dispatch.active_topics_merge_threshold",
        0.78,
        "Cosine merge threshold for active-topic groups",
    )
    _upsert(conn, "dispatch.theme_queue_ttl_hours", 24, "TTL for queued theme rewrite jobs")


def downgrade() -> None:
    op.drop_index("ix_theme_rewrite_job_status_queued", table_name="theme_rewrite_job")
    op.drop_table("theme_rewrite_job")
    op.drop_index("ix_active_topic_snapshot_status_built", table_name="active_topic_snapshot")
    op.drop_table("active_topic_snapshot")
    op.drop_column("draft", "generation_meta")
    op.drop_column("draft", "generation_mode")
    conn = op.get_bind()
    for key in (
        "dispatch.mode",
        "dispatch.active_topics_window_hours",
        "dispatch.active_topics_min_materials",
        "dispatch.active_topics_min_sources",
        "dispatch.active_topics_merge_threshold",
        "dispatch.theme_queue_ttl_hours",
    ):
        conn.execute(sa.text("DELETE FROM app_setting WHERE key = :key"), {"key": key})
