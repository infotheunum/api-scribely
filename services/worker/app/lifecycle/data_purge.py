"""TTL purge for stale ingest rows — cuts Postgres CPU/TOAST without touching drafts.

Trends lookback is hours; clustering window is ~24h; editorial near-dup is 48h.
Keeping 7 days of orphan raw/cluster is plenty; older rows only inflate bills.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from db.app_settings import get_setting
from db.enums import ThemeRewriteJobStatus
from db.models import (
    ClusterContext,
    ClusterQuarantine,
    Draft,
    NewsCluster,
    RawItem,
    ThemeRewriteJob,
)
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ENABLED_KEY = "lifecycle.data_purge_enabled"
RAW_RETENTION_DAYS_KEY = "lifecycle.raw_item_retention_days"
CLUSTER_RETENTION_DAYS_KEY = "lifecycle.cluster_retention_days"
EMBED_RETENTION_HOURS_KEY = "lifecycle.embedding_retention_hours"
BATCH_SIZE_KEY = "lifecycle.data_purge_batch_size"

DEFAULT_ENABLED = True
DEFAULT_RAW_RETENTION_DAYS = 7
DEFAULT_CLUSTER_RETENTION_DAYS = 7
# Covers clustering window (24h) + editorial near-dup (48h) with slack.
DEFAULT_EMBED_RETENTION_HOURS = 72
DEFAULT_BATCH_SIZE = 2000

_ACTIVE_THEME = (ThemeRewriteJobStatus.QUEUED, ThemeRewriteJobStatus.IN_FLIGHT)


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if value is None:
        return default
    return bool(value)


def run_data_purge_cycle(db: Session, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    if not _as_bool(get_setting(db, ENABLED_KEY, DEFAULT_ENABLED), DEFAULT_ENABLED):
        return {"skipped": True}

    raw_days = max(2, int(get_setting(db, RAW_RETENTION_DAYS_KEY, DEFAULT_RAW_RETENTION_DAYS)))
    cluster_days = max(
        2, int(get_setting(db, CLUSTER_RETENTION_DAYS_KEY, DEFAULT_CLUSTER_RETENTION_DAYS))
    )
    embed_hours = max(
        48, int(get_setting(db, EMBED_RETENTION_HOURS_KEY, DEFAULT_EMBED_RETENTION_HOURS))
    )
    batch = max(100, min(10_000, int(get_setting(db, BATCH_SIZE_KEY, DEFAULT_BATCH_SIZE))))

    raw_cutoff = now - timedelta(days=raw_days)
    cluster_cutoff = now - timedelta(days=cluster_days)
    embed_cutoff = now - timedelta(hours=embed_hours)

    raw_deleted = _purge_raw_items(db, cutoff=raw_cutoff, batch=batch)
    clusters_deleted = _purge_orphan_clusters(db, cutoff=cluster_cutoff, batch=batch)
    embeds_cleared = _clear_stale_embeddings(db, cutoff=embed_cutoff, batch=batch)
    db.commit()

    stats = {
        "raw_items": raw_deleted,
        "clusters": clusters_deleted,
        "embeddings_cleared": embeds_cleared,
        "raw_days": raw_days,
        "cluster_days": cluster_days,
        "embed_hours": embed_hours,
    }
    if raw_deleted or clusters_deleted or embeds_cleared:
        logger.info("data purge: %s", stats)
    return stats


def _purge_raw_items(db: Session, *, cutoff: datetime, batch: int) -> int:
    """Delete old raw rows except those still attached to a drafted cluster.

    Regenerate / source comparison needs RawItem bodies for existing drafts.
    """
    drafted_clusters = select(Draft.cluster_id)
    ids = db.scalars(
        select(RawItem.id)
        .where(
            RawItem.fetched_at < cutoff,
            # Unclustered or orphan-cluster raw is safe; drafted clusters keep members.
            (RawItem.cluster_id.is_(None)) | (RawItem.cluster_id.not_in(drafted_clusters)),
        )
        .limit(batch)
    ).all()
    if not ids:
        return 0
    result = db.execute(delete(RawItem).where(RawItem.id.in_(ids)))
    return int(result.rowcount or 0)


def _purge_orphan_clusters(db: Session, *, cutoff: datetime, batch: int) -> int:
    """Delete old clusters that have no draft and no active theme job."""
    drafted = select(Draft.cluster_id)
    active_theme = select(ThemeRewriteJob.cluster_id).where(
        ThemeRewriteJob.status.in_(_ACTIVE_THEME),
        ThemeRewriteJob.cluster_id.is_not(None),
    )
    ids = db.scalars(
        select(NewsCluster.id)
        .where(
            NewsCluster.created_at < cutoff,
            NewsCluster.id.not_in(drafted),
            NewsCluster.id.not_in(active_theme),
        )
        .limit(batch)
    ).all()
    if not ids:
        return 0

    # Detach leftovers so FK deletes do not fail.
    db.execute(update(RawItem).where(RawItem.cluster_id.in_(ids)).values(cluster_id=None))
    db.execute(
        update(ThemeRewriteJob).where(ThemeRewriteJob.cluster_id.in_(ids)).values(cluster_id=None)
    )
    db.execute(delete(ClusterContext).where(ClusterContext.cluster_id.in_(ids)))
    db.execute(delete(ClusterQuarantine).where(ClusterQuarantine.cluster_id.in_(ids)))
    result = db.execute(delete(NewsCluster).where(NewsCluster.id.in_(ids)))
    return int(result.rowcount or 0)


def _clear_stale_embeddings(db: Session, *, cutoff: datetime, batch: int) -> int:
    """Null old vectors kept only for drafted rows — shrinks TOAST, keeps rows."""
    recent_draft_clusters = select(Draft.cluster_id).where(Draft.created_at >= cutoff)

    raw_ids = db.scalars(
        select(RawItem.id)
        .where(
            RawItem.embedding.is_not(None),
            RawItem.fetched_at < cutoff,
        )
        .limit(batch)
    ).all()
    cleared = 0
    if raw_ids:
        result = db.execute(update(RawItem).where(RawItem.id.in_(raw_ids)).values(embedding=None))
        cleared += int(result.rowcount or 0)

    cluster_ids = db.scalars(
        select(NewsCluster.id)
        .where(
            NewsCluster.embedding.is_not(None),
            NewsCluster.created_at < cutoff,
            NewsCluster.id.not_in(recent_draft_clusters),
        )
        .limit(batch)
    ).all()
    if cluster_ids:
        result = db.execute(
            update(NewsCluster).where(NewsCluster.id.in_(cluster_ids)).values(embedding=None)
        )
        cleared += int(result.rowcount or 0)
    return cleared
