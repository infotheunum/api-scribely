"""Build active-topic snapshots from own RawItem / NewsCluster embeddings."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from db.app_settings import get_setting
from db.enums import ActiveTopicSnapshotStatus
from db.models import ActiveTopicSnapshot, NewsCluster, RawItem
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

logger = logging.getLogger(__name__)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    # Embeddings are L2-normalized at encode time → cosine == dot product.
    return sum(x * y for x, y in zip(a, b, strict=True))

WINDOW_HOURS_KEY = "dispatch.active_topics_window_hours"
MIN_MATERIALS_KEY = "dispatch.active_topics_min_materials"
MIN_SOURCES_KEY = "dispatch.active_topics_min_sources"
MERGE_THRESHOLD_KEY = "dispatch.active_topics_merge_threshold"

DEFAULT_WINDOW_HOURS = 6
DEFAULT_MIN_MATERIALS = 3
DEFAULT_MIN_SOURCES = 2
DEFAULT_MERGE_THRESHOLD = 0.78


@dataclass
class _TopicGroup:
    embedding: list[float]
    cluster_ids: list[uuid.UUID] = field(default_factory=list)
    items: list[RawItem] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)
    source_ids: set[uuid.UUID] = field(default_factory=set)
    priority: float = 0.0


def _cluster_embedding(cluster: NewsCluster) -> list[float] | None:
    if cluster.embedding:
        return list(cluster.embedding)
    for item in cluster.raw_items:
        if item.embedding:
            return list(item.embedding)
    return None


def _best_title(items: list[RawItem]) -> str:
    ranked = sorted(
        items,
        key=lambda i: (
            1 if i.is_full_text else 0,
            len(i.body or ""),
            -(i.source.tier if i.source else 99),
        ),
        reverse=True,
    )
    for item in ranked:
        title = (item.title or "").strip()
        if title:
            return title
    return "Untitled topic"


def build_active_topic_snapshots(
    db: Session, *, now: datetime | None = None
) -> list[ActiveTopicSnapshot]:
    """Supersede previous active rows and insert a new hourly snapshot set."""
    moment = now or datetime.now(UTC)
    window_hours = max(1, int(get_setting(db, WINDOW_HOURS_KEY, DEFAULT_WINDOW_HOURS)))
    min_materials = max(1, int(get_setting(db, MIN_MATERIALS_KEY, DEFAULT_MIN_MATERIALS)))
    min_sources = max(1, int(get_setting(db, MIN_SOURCES_KEY, DEFAULT_MIN_SOURCES)))
    merge_threshold = float(get_setting(db, MERGE_THRESHOLD_KEY, DEFAULT_MERGE_THRESHOLD))
    since = moment - timedelta(hours=window_hours)

    clusters = list(
        db.scalars(
            select(NewsCluster)
            .where(NewsCluster.created_at >= since)
            .options(
                joinedload(NewsCluster.raw_items).joinedload(RawItem.source),
            )
            .order_by(NewsCluster.priority_score.desc())
        ).unique()
    )

    groups: list[_TopicGroup] = []
    for cluster in clusters:
        emb = _cluster_embedding(cluster)
        if not emb or not cluster.raw_items:
            continue
        best: tuple[_TopicGroup, float] | None = None
        for group in groups:
            score = _cosine_similarity(emb, group.embedding)
            if score >= merge_threshold and (best is None or score > best[1]):
                best = (group, score)
        if best is None:
            group = _TopicGroup(embedding=emb)
            groups.append(group)
        else:
            group = best[0]
        group.cluster_ids.append(cluster.id)
        group.priority = max(group.priority, float(cluster.priority_score or 0.0))
        for item in cluster.raw_items:
            group.items.append(item)
            if item.title:
                group.titles.append(item.title.strip())
            if item.source_id:
                group.source_ids.add(item.source_id)

    db.execute(
        update(ActiveTopicSnapshot)
        .where(ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE)
        .values(status=ActiveTopicSnapshotStatus.SUPERSEDED)
    )

    created: list[ActiveTopicSnapshot] = []
    scored: list[tuple[float, _TopicGroup]] = []
    for group in groups:
        material_count = len(group.items)
        source_count = len(group.source_ids)
        if material_count < min_materials or source_count < min_sources:
            continue
        rank = material_count * 1.0 + source_count * 1.5 + group.priority * 0.1
        scored.append((rank, group))
    scored.sort(key=lambda row: row[0], reverse=True)

    for rank, group in scored[:40]:
        # Dedupe member refs by raw_item id while keeping order.
        seen: set[str] = set()
        member_refs: list[dict] = []
        headlines: list[str] = []
        for item in sorted(
            group.items,
            key=lambda i: (1 if i.is_full_text else 0, len(i.body or "")),
            reverse=True,
        ):
            key = str(item.id)
            if key in seen:
                continue
            seen.add(key)
            member_refs.append(
                {
                    "raw_item_id": key,
                    "cluster_id": str(item.cluster_id) if item.cluster_id else None,
                    "title": item.title,
                    "url": item.url,
                    "source_name": item.source.name if item.source else "",
                    "source_id": str(item.source_id) if item.source_id else None,
                    "language": item.language,
                    "body_chars": len(item.body or ""),
                    "is_full_text": bool(item.is_full_text),
                }
            )
            if item.title and item.title not in headlines:
                headlines.append(item.title)
        row = ActiveTopicSnapshot(
            id=uuid.uuid4(),
            built_at=moment,
            window_hours=window_hours,
            title=_best_title(group.items),
            score=float(rank),
            material_count=len(member_refs),
            source_count=len(group.source_ids),
            headlines=headlines[:8],
            member_refs=member_refs,
            status=ActiveTopicSnapshotStatus.ACTIVE,
        )
        db.add(row)
        created.append(row)

    db.flush()
    logger.info(
        "active_topics built=%s window_h=%s clusters_scanned=%s",
        len(created),
        window_hours,
        len(clusters),
    )
    return created


def list_active_topics(db: Session) -> tuple[datetime | None, int, list[ActiveTopicSnapshot]]:
    rows = list(
        db.scalars(
            select(ActiveTopicSnapshot)
            .where(ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE)
            .order_by(ActiveTopicSnapshot.score.desc())
        )
    )
    if not rows:
        return None, DEFAULT_WINDOW_HOURS, []
    return rows[0].built_at, rows[0].window_hours, rows
