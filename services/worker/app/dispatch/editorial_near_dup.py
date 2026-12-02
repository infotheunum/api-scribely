"""Pre-dispatch gate: stop a second angle of a story already drafted."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from db.app_settings import get_setting
from db.models import Draft, NewsCluster
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only
from worker_app.dedup.embeddings import cosine_similarity

logger = logging.getLogger(__name__)

ENABLED_KEY = "dispatch.editorial_near_dup_enabled"
THRESHOLD_KEY = "dispatch.editorial_near_dup_threshold"
HOURS_KEY = "dispatch.editorial_near_dup_hours"

DEFAULT_ENABLED = True
DEFAULT_THRESHOLD = 0.92
DEFAULT_HOURS = 48


@dataclass(frozen=True)
class NearDupMatch:
    peer_cluster_id: uuid.UUID
    score: float


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if value is None:
        return default
    return bool(value)


def find_editorial_near_duplicate(
    db: Session,
    cluster: NewsCluster,
    *,
    now: datetime | None = None,
) -> NearDupMatch | None:
    """Return the closest recent drafted peer above the editorial threshold."""
    if not _as_bool(get_setting(db, ENABLED_KEY, DEFAULT_ENABLED), DEFAULT_ENABLED):
        return None
    embedding = cluster.embedding
    if not embedding:
        return None

    threshold = float(get_setting(db, THRESHOLD_KEY, DEFAULT_THRESHOLD))
    hours = max(1, int(get_setting(db, HOURS_KEY, DEFAULT_HOURS)))
    since = (now or datetime.now(UTC)) - timedelta(hours=hours)

    peers = db.scalars(
        select(NewsCluster)
        .join(Draft, Draft.cluster_id == NewsCluster.id)
        .where(
            NewsCluster.id != cluster.id,
            NewsCluster.embedding.is_not(None),
            Draft.created_at >= since,
        )
        .options(load_only(NewsCluster.id, NewsCluster.embedding))
    ).all()

    best: NearDupMatch | None = None
    for peer in peers:
        if not peer.embedding:
            continue
        try:
            score = cosine_similarity(list(embedding), list(peer.embedding))
        except (TypeError, ValueError):
            continue
        if score < threshold:
            continue
        if best is None or score > best.score:
            best = NearDupMatch(peer_cluster_id=peer.id, score=score)

    if best is not None:
        logger.info(
            "editorial near-dup cluster=%s peer=%s score=%.4f threshold=%.2f",
            cluster.id,
            best.peer_cluster_id,
            best.score,
            threshold,
        )
    return best
