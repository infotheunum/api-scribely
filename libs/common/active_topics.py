"""Build active-topic snapshots from own RawItem / NewsCluster embeddings."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from db.app_settings import get_setting
from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
from db.models import ActiveTopicSnapshot, NewsCluster, RawItem, ThemeRewriteJob
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS, theme_member_source_chars
from common.sponsor_markers import text_looks_sponsored

logger = logging.getLogger(__name__)


def _group_source_chars(group: _TopicGroup) -> int:
    """Sum of stored RawItem bodies — skip headline-only RSS for Trends."""
    return sum(len((item.body or "").strip()) for item in group.items)


def _raw_item_is_sponsored(item: RawItem) -> bool:
    """Sponsored / partner articles must never become Trends cards."""
    return text_looks_sponsored(item.title, item.body)


def _snapshot_looks_sponsored(db: Session, row: ActiveTopicSnapshot) -> bool:
    """True when a carried card still points at sponsored source material."""
    headline_blob = "\n".join(h for h in (row.headlines or []) if isinstance(h, str))
    if text_looks_sponsored(row.title, headline_blob):
        return True
    raw_ids: list[uuid.UUID] = []
    for ref in row.member_refs or []:
        if not isinstance(ref, dict):
            continue
        raw = ref.get("raw_item_id")
        if not raw:
            continue
        try:
            raw_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not raw_ids:
        return False
    for item in db.scalars(select(RawItem).where(RawItem.id.in_(raw_ids))):
        if _raw_item_is_sponsored(item):
            return True
    return False


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    # Embeddings are L2-normalized at encode time → cosine == dot product.
    return sum(x * y for x, y in zip(a, b, strict=True))


WINDOW_HOURS_KEY = "dispatch.active_topics_window_hours"
MIN_MATERIALS_KEY = "dispatch.active_topics_min_materials"
MIN_SOURCES_KEY = "dispatch.active_topics_min_sources"
MERGE_THRESHOLD_KEY = "dispatch.active_topics_merge_threshold"
# Keep picked topics out of rebuild for this many hours (covers double-gen).
PICK_RETENTION_HOURS_KEY = "dispatch.active_topics_pick_retention_hours"
# Re-surface previous ACTIVE cards when the lookback window is thin.
CARRY_HOURS_KEY = "dispatch.active_topics_carry_hours"
LIST_FLOOR_KEY = "dispatch.active_topics_list_floor"
# Throttle empty-list auto-rebuild from GET active-topics (seconds).
AUTO_REBUILD_COOLDOWN_KEY = "dispatch.active_topics_auto_rebuild_cooldown_sec"
DEFAULT_AUTO_REBUILD_COOLDOWN_SEC = 120
LAST_AUTO_REBUILD_AT_KEY = "dispatch.active_topics_last_auto_rebuild_at"

# Rolling lookback: midday/quiet RSS hours rarely yield 8 multi-source cards
# in 3h — 6h keeps Trends usable while recency boost still prefers fresher.
DEFAULT_WINDOW_HOURS = 6
# One solid article (≥ THEME_MIN_SOURCE_CHARS) is enough for Trends / Queue.
DEFAULT_MIN_MATERIALS = 1
DEFAULT_MIN_SOURCES = 1
DEFAULT_MERGE_THRESHOLD = 0.78
DEFAULT_PICK_RETENTION_HOURS = 48
# Keep prior ACTIVE up to this age when the new build is sparse.
DEFAULT_CARRY_HOURS = 12
# Target minimum cards after rebuild (carry fills the gap; hard cap still 40).
DEFAULT_LIST_FLOOR = 8
# When the normal window is empty OR below list_floor, widen once so Trends
# is not thin after editors claim cards or during quiet news hours.
STARVATION_WINDOW_HOURS = 18
STARVATION_MIN_MATERIALS = 1
STARVATION_MIN_SOURCES = 1
# Weight of freshness vs volume so hourly rebuild prefers newer stories
# (must outweigh a +1 source gap across the lookback window).
_RECENCY_RANK_WEIGHT = 16.0
# Jaccard overlap of cluster/url keys vs a picked topic → skip on rebuild.
_PICK_OVERLAP_FLOOR = 0.45

_OPEN_JOB_STATUSES = (
    ThemeRewriteJobStatus.QUEUED,
    ThemeRewriteJobStatus.IN_FLIGHT,
    ThemeRewriteJobStatus.DONE,
)
# Blocks return-to-list / retry while worker still owns the job.
_LIVE_JOB_STATUSES = (
    ThemeRewriteJobStatus.QUEUED,
    ThemeRewriteJobStatus.IN_FLIGHT,
)
RETRYABLE_JOB_STATUSES = (
    ThemeRewriteJobStatus.FAILED,
    ThemeRewriteJobStatus.CANCELLED,
    ThemeRewriteJobStatus.EXPIRED,
)
# Backward-compatible alias for callers that imported the private name.
_RETRYABLE_JOB_STATUSES = RETRYABLE_JOB_STATUSES

_TITLE_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "at",
        "as",
        "by",
        "from",
        "is",
        "are",
        "its",
        "new",
        "after",
        "over",
        "into",
        "about",
        "says",
        "said",
        "will",
        "has",
        "have",
        "been",
        "vs",
        "и",
        "на",
        "по",
        "в",
        "с",
        "к",
        "из",
        "за",
        "о",
        "об",
        "для",
        "от",
        "это",
        "как",
    }
)
_DEAL_MARKERS = frozenset(
    {
        "raise",
        "raises",
        "raised",
        "funding",
        "fund",
        "valuation",
        "million",
        "billion",
        "mln",
        "mrd",
        "unicorn",
        "round",
        "привлекла",
        "привлекли",
        "оценке",
        "оценка",
        "млн",
        "млрд",
    }
)
_TOKEN_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+", re.UNICODE)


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


def _item_timestamp(item: RawItem) -> datetime | None:
    ts = item.fetched_at or item.published_at
    if ts is None:
        return None
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts


def _group_newest_at(group: _TopicGroup) -> datetime | None:
    newest: datetime | None = None
    for item in group.items:
        ts = _item_timestamp(item)
        if ts is None:
            continue
        if newest is None or ts > newest:
            newest = ts
    return newest


def _recency_rank_boost(newest: datetime | None, *, moment: datetime, window_hours: int) -> float:
    """0 when oldest-in-window; full weight when just fetched."""
    if newest is None or window_hours <= 0:
        return 0.0
    age_h = max(0.0, (moment - newest).total_seconds() / 3600.0)
    freshness = max(0.0, 1.0 - age_h / float(window_hours))
    return freshness * _RECENCY_RANK_WEIGHT


def _lang_title_rank(language: str | None) -> int:
    """Prefer RU, then EN, then everything else as translate input."""
    lang = (language or "").strip().lower()
    if lang.startswith("ru"):
        return 3
    if lang.startswith("en"):
        return 2
    return 1


_CYR_ANY = re.compile(r"[А-Яа-яЁё]")


def _title_needs_ru(title: str) -> bool:
    """True for pure Latin (EN/DE/…) headlines that still need a RU card title."""
    raw = (title or "").strip()
    if not raw:
        return False
    if _CYR_ANY.search(raw):
        return False
    return bool(re.search(r"[A-Za-zÄÖÜäöüß]", raw))


def _snapshot_source_lang(row: ActiveTopicSnapshot) -> str | None:
    """Best-effort language from member_refs (copied from RawItem at build)."""
    refs = row.member_refs or []
    ranked: list[tuple[int, str]] = []
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        lang = ref.get("language")
        if not isinstance(lang, str) or not lang.strip():
            continue
        ranked.append((_lang_title_rank(lang), lang.strip()))
    if not ranked:
        return None
    ranked.sort(key=lambda row: row[0], reverse=True)
    return ranked[0][1]


def _best_title_item(items: list[RawItem]) -> RawItem | None:
    """Pick the best card-title source: RU text/lang first, then EN, then other."""
    from common.topic_title_ru import is_predominantly_russian

    ranked = sorted(
        items,
        key=lambda i: (
            # Prefer an already-Russian headline when sources are mixed.
            1 if is_predominantly_russian(i.title or "") else 0,
            _lang_title_rank(i.language),
            1 if i.is_full_text else 0,
            len(i.body or ""),
            -(i.source.tier if i.source else 99),
        ),
        reverse=True,
    )
    for item in ranked:
        if (item.title or "").strip():
            return item
    return None


def _best_title(items: list[RawItem]) -> str:
    item = _best_title_item(items)
    if item is None:
        return "Untitled topic"
    return (item.title or "").strip() or "Untitled topic"


def _normalize_url(url: str | None) -> str | None:
    raw = (url or "").strip()
    if not raw.startswith("http"):
        return None
    try:
        parsed = urlparse(raw)
    except Exception:
        return None
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").rstrip("/").lower()
    if not host:
        return None
    return f"{host}{path}"


def _title_tokens(*texts: str) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        for match in _TOKEN_RE.findall((text or "").lower()):
            if len(match) < 3 or match in _TITLE_STOPWORDS:
                continue
            tokens.add(match)
    return tokens


def member_cluster_ids(member_refs: list | None) -> set[str]:
    """Stable ids for overlap checks across rebuilds (clusters / raw fallback)."""
    out: set[str] = set()
    for ref in member_refs or []:
        if not isinstance(ref, dict):
            continue
        cluster_id = ref.get("cluster_id")
        if cluster_id:
            out.add(f"cluster:{cluster_id}")
            continue
        raw_id = ref.get("raw_item_id")
        if raw_id:
            out.add(f"raw:{raw_id}")
    return out


def member_claim_keys(member_refs: list | None, *, title: str | None = None) -> set[str]:
    """Claim fingerprint: clusters + canonical URLs + title tokens."""
    out = member_cluster_ids(member_refs)
    titles = [title] if title else []
    for ref in member_refs or []:
        if not isinstance(ref, dict):
            continue
        norm = _normalize_url(ref.get("url") if isinstance(ref.get("url"), str) else None)
        if norm:
            out.add(f"url:{norm}")
        ref_title = ref.get("title")
        if isinstance(ref_title, str) and ref_title.strip():
            titles.append(ref_title)
    for token in _title_tokens(*titles):
        out.add(f"tok:{token}")
    return out


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _keys_by_prefix(keys: set[str], prefix: str) -> set[str]:
    return {k[len(prefix) :] for k in keys if k.startswith(prefix)}


def stories_overlap(a: set[str], b: set[str]) -> bool:
    """True when two topics look like the same story (clusters/URLs/titles)."""
    if not a or not b:
        return False
    # Any shared article URL → same story.
    if _keys_by_prefix(a, "url:") & _keys_by_prefix(b, "url:"):
        return True
    cluster_a = {k for k in a if k.startswith(("cluster:", "raw:"))}
    cluster_b = {k for k in b if k.startswith(("cluster:", "raw:"))}
    if _jaccard(cluster_a, cluster_b) >= _PICK_OVERLAP_FLOOR:
        return True
    # Full fingerprint jaccard (clusters+urls+tokens).
    if _jaccard(a, b) >= _PICK_OVERLAP_FLOOR:
        return True
    tok_a = _keys_by_prefix(a, "tok:")
    tok_b = _keys_by_prefix(b, "tok:")
    shared = tok_a & tok_b
    distinctive = {t for t in shared if t not in _DEAL_MARKERS and len(t) >= 5}
    # Same named entity + funding/deal language on both sides (EN↔RU Aikido).
    # Require ≥2 distinctive tokens so generic shared stop-phrases and two
    # unrelated raises do not collapse together.
    if len(distinctive) >= 2 and (
        (shared & _DEAL_MARKERS) or ((tok_a & _DEAL_MARKERS) and (tok_b & _DEAL_MARKERS))
    ):
        return True
    return False


def _group_claim_keys(group: _TopicGroup) -> set[str]:
    ids = {f"cluster:{cid}" for cid in group.cluster_ids}
    if not ids:
        ids = {f"raw:{item.id}" for item in group.items}
    for item in group.items:
        norm = _normalize_url(item.url)
        if norm:
            ids.add(f"url:{norm}")
    for token in _title_tokens(_best_title(group.items), *group.titles[:8]):
        ids.add(f"tok:{token}")
    return ids


def _mark_topic_picked_with_siblings(
    db: Session, topic: ActiveTopicSnapshot
) -> ActiveTopicSnapshot:
    """ACTIVE → PICKED for topic + overlapping ACTIVE siblings (same story)."""
    keys = member_claim_keys(topic.member_refs, title=topic.title)
    topic.status = ActiveTopicSnapshotStatus.PICKED
    siblings = 0
    for other in db.scalars(
        select(ActiveTopicSnapshot).where(
            ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE,
            ActiveTopicSnapshot.id != topic.id,
        )
    ):
        other_keys = member_claim_keys(other.member_refs, title=other.title)
        if stories_overlap(keys, other_keys):
            other.status = ActiveTopicSnapshotStatus.PICKED
            siblings += 1
    db.flush()
    if siblings:
        logger.info("active_topic claim id=%s also_picked_siblings=%s", topic.id, siblings)
    return topic


def claim_active_topic(db: Session, topic: ActiveTopicSnapshot) -> ActiveTopicSnapshot:
    """Mark topic picked so it leaves the editor list and stays out of rebuilds.

    Also marks overlapping ACTIVE cards PICKED (same story, other cluster UUIDs)
    so editors cannot double-gen EN/EU variants of one event.
    """
    if topic.status == ActiveTopicSnapshotStatus.PICKED:
        raise ValueError("active_topic_already_picked")
    if topic.status != ActiveTopicSnapshotStatus.ACTIVE:
        raise ValueError("active_topic_not_pickable")
    if topic_has_open_theme_job(db, topic.id):
        raise ValueError("active_topic_already_queued")

    keys = member_claim_keys(topic.member_refs, title=topic.title)
    # Block enqueue when an already-picked/done theme covers the same story.
    pick_retention = max(
        DEFAULT_WINDOW_HOURS,
        int(get_setting(db, PICK_RETENTION_HOURS_KEY, DEFAULT_PICK_RETENTION_HOURS)),
    )
    claimed = _claimed_story_key_sets(db, since=datetime.now(UTC) - timedelta(hours=pick_retention))
    if any(stories_overlap(keys, other) for other in claimed):
        raise ValueError("active_topic_same_story_already_taken")

    return _mark_topic_picked_with_siblings(db, topic)


def dismiss_active_topic(db: Session, topic: ActiveTopicSnapshot) -> ActiveTopicSnapshot:
    """Editor marks theme not relevant — leave Trends, no rewrite job.

    Idempotent when already PICKED. Unlike claim for enqueue, overlap with an
    earlier pick is fine: we still hide the card so junk does not stick around.
    """
    if topic.status == ActiveTopicSnapshotStatus.PICKED:
        return topic
    if topic.status != ActiveTopicSnapshotStatus.ACTIVE:
        raise ValueError("active_topic_not_pickable")
    if topic_has_live_theme_job(db, topic.id):
        raise ValueError("active_topic_already_queued")
    result = _mark_topic_picked_with_siblings(db, topic)
    logger.info("active_topic dismissed id=%s", topic.id)
    return result


def topic_has_open_theme_job(db: Session, topic_id: uuid.UUID) -> bool:
    row = db.scalar(
        select(ThemeRewriteJob.id)
        .where(
            ThemeRewriteJob.active_topic_id == topic_id,
            ThemeRewriteJob.status.in_(_OPEN_JOB_STATUSES),
        )
        .limit(1)
    )
    return row is not None


def topic_has_live_theme_job(db: Session, topic_id: uuid.UUID) -> bool:
    """True when a job is still queued or running (not terminal)."""
    return get_live_theme_job(db, topic_id) is not None


def get_live_theme_job(db: Session, topic_id: uuid.UUID) -> ThemeRewriteJob | None:
    """Newest QUEUED / IN_FLIGHT job for the topic, if any."""
    return db.scalar(
        select(ThemeRewriteJob)
        .where(
            ThemeRewriteJob.active_topic_id == topic_id,
            ThemeRewriteJob.status.in_(_LIVE_JOB_STATUSES),
        )
        .order_by(ThemeRewriteJob.queued_at.desc())
        .limit(1)
    )


THEME_IN_FLIGHT_TTL_MINUTES_KEY = "dispatch.theme_in_flight_ttl_minutes"
DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES = 15


def clear_stale_in_flight_theme_jobs(
    db: Session, topic_id: uuid.UUID, *, now: datetime | None = None
) -> list[ThemeRewriteJob]:
    """Mark stuck IN_FLIGHT as FAILED so Retry is not blocked after rewrite outages."""
    moment = now or datetime.now(UTC)
    ttl = max(
        1,
        int(
            get_setting(
                db,
                THEME_IN_FLIGHT_TTL_MINUTES_KEY,
                DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES,
            )
        ),
    )
    cutoff = moment - timedelta(minutes=ttl)
    cleared: list[ThemeRewriteJob] = []
    for job in db.scalars(
        select(ThemeRewriteJob).where(
            ThemeRewriteJob.active_topic_id == topic_id,
            ThemeRewriteJob.status == ThemeRewriteJobStatus.IN_FLIGHT,
        )
    ):
        started = job.started_at or job.queued_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        if started >= cutoff:
            continue
        job.status = ThemeRewriteJobStatus.FAILED
        job.error = "stale_in_flight_cleared_for_retry"
        job.finished_at = moment
        cleared.append(job)
    if cleared:
        db.flush()
        logger.info(
            "theme stale_in_flight cleared topic=%s n=%s",
            topic_id,
            len(cleared),
        )
    return cleared


def restore_active_topic_to_list(db: Session, topic: ActiveTopicSnapshot) -> ActiveTopicSnapshot:
    """PICKED → ACTIVE so the card reappears after a failed/cancelled job."""
    if topic.status != ActiveTopicSnapshotStatus.PICKED:
        raise ValueError("active_topic_not_picked")
    if topic_has_live_theme_job(db, topic.id):
        raise ValueError("active_topic_already_queued")
    topic.status = ActiveTopicSnapshotStatus.ACTIVE
    db.flush()
    logger.info("active_topic restored_to_list id=%s", topic.id)
    return topic


def _claimed_story_key_sets(db: Session, *, since: datetime) -> list[set[str]]:
    """Story fingerprints already taken into work — hide from list / skip rebuild."""
    claimed: list[set[str]] = []
    picked_rows = db.scalars(
        select(ActiveTopicSnapshot).where(
            ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.PICKED,
            ActiveTopicSnapshot.created_at >= since,
        )
    )
    for row in picked_rows:
        keys = member_claim_keys(row.member_refs, title=row.title)
        if keys:
            claimed.append(keys)

    job_topics = db.scalars(
        select(ActiveTopicSnapshot)
        .join(ThemeRewriteJob, ThemeRewriteJob.active_topic_id == ActiveTopicSnapshot.id)
        .where(
            ThemeRewriteJob.status.in_(_OPEN_JOB_STATUSES),
            ThemeRewriteJob.queued_at >= since,
        )
    )
    seen_topic_ids: set[uuid.UUID] = set()
    for row in job_topics:
        if row.id in seen_topic_ids:
            continue
        seen_topic_ids.add(row.id)
        keys = member_claim_keys(row.member_refs, title=row.title)
        if keys:
            claimed.append(keys)
    return claimed


def _overlaps_claimed(group_ids: set[str], claimed: list[set[str]]) -> bool:
    for other in claimed:
        if stories_overlap(group_ids, other):
            return True
    return False


def _clone_active_snapshot(
    old: ActiveTopicSnapshot,
    *,
    moment: datetime,
    window_hours: int,
) -> ActiveTopicSnapshot:
    """Re-emit a previous ACTIVE card into the new snapshot batch."""
    return ActiveTopicSnapshot(
        id=uuid.uuid4(),
        built_at=moment,
        window_hours=window_hours,
        title=old.title,
        score=float(old.score or 0.0),
        material_count=int(old.material_count or 0),
        source_count=int(old.source_count or 0),
        headlines=list(old.headlines or []),
        member_refs=list(old.member_refs or []),
        status=ActiveTopicSnapshotStatus.ACTIVE,
    )


def build_active_topic_snapshots(
    db: Session, *, now: datetime | None = None
) -> list[ActiveTopicSnapshot]:
    """Supersede previous active rows and insert a new hourly snapshot set.

    Never empties the editor list on a thin rebuild: previous ACTIVE cards
    are carried forward (within carry hours) until the list floor is met.
    If the lookback yields zero candidates and there is nothing to carry,
    existing ACTIVE rows are left untouched.
    """
    moment = now or datetime.now(UTC)
    window_hours = max(1, int(get_setting(db, WINDOW_HOURS_KEY, DEFAULT_WINDOW_HOURS)))
    min_materials = max(1, int(get_setting(db, MIN_MATERIALS_KEY, DEFAULT_MIN_MATERIALS)))
    min_sources = max(1, int(get_setting(db, MIN_SOURCES_KEY, DEFAULT_MIN_SOURCES)))
    merge_threshold = float(get_setting(db, MERGE_THRESHOLD_KEY, DEFAULT_MERGE_THRESHOLD))
    pick_retention = max(
        window_hours,
        int(get_setting(db, PICK_RETENTION_HOURS_KEY, DEFAULT_PICK_RETENTION_HOURS)),
    )
    carry_hours = max(
        window_hours,
        int(get_setting(db, CARRY_HOURS_KEY, DEFAULT_CARRY_HOURS)),
    )
    list_floor = max(1, int(get_setting(db, LIST_FLOOR_KEY, DEFAULT_LIST_FLOOR)))
    since = moment - timedelta(hours=window_hours)
    pick_since = moment - timedelta(hours=pick_retention)
    carry_since = moment - timedelta(hours=carry_hours)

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
    skipped_sponsored_items = 0
    skipped_sponsored_clusters = 0
    for cluster in clusters:
        emb = _cluster_embedding(cluster)
        if not emb or not cluster.raw_items:
            continue
        clean_items = [item for item in cluster.raw_items if not _raw_item_is_sponsored(item)]
        skipped_sponsored_items += len(cluster.raw_items) - len(clean_items)
        if not clean_items:
            skipped_sponsored_clusters += 1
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
        for item in clean_items:
            group.items.append(item)
            if item.title:
                group.titles.append(item.title.strip())
            if item.source_id:
                group.source_ids.add(item.source_id)

    # Expire stale picks so retention is bounded; keep recent PICKED for exclusion.
    db.execute(
        update(ActiveTopicSnapshot)
        .where(
            ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.PICKED,
            ActiveTopicSnapshot.created_at < pick_since,
        )
        .values(status=ActiveTopicSnapshotStatus.SUPERSEDED)
    )

    claimed = _claimed_story_key_sets(db, since=pick_since)
    previous_active = list(
        db.scalars(
            select(ActiveTopicSnapshot)
            .where(
                ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE,
                ActiveTopicSnapshot.created_at >= carry_since,
            )
            .order_by(ActiveTopicSnapshot.score.desc())
        )
    )
    # ACTIVE rows that list/carry would actually show (not claimed, not sponsored).
    carryable_previous = [
        old
        for old in previous_active
        if not _snapshot_looks_sponsored(db, old)
        and not _overlaps_claimed(
            member_claim_keys(old.member_refs, title=old.title), claimed
        )
    ]

    scored: list[tuple[float, _TopicGroup]] = []
    skipped_picked = 0
    skipped_stale = 0
    skipped_thin = 0
    for group in groups:
        material_count = len(group.items)
        source_count = len(group.source_ids)
        if material_count < min_materials or source_count < min_sources:
            continue
        if _group_source_chars(group) < THEME_MIN_SOURCE_CHARS:
            skipped_thin += 1
            continue
        newest = _group_newest_at(group)
        # Drop stories whose freshest material is outside the lookback window.
        if newest is None or newest < since:
            skipped_stale += 1
            continue
        if _overlaps_claimed(_group_claim_keys(group), claimed):
            skipped_picked += 1
            continue
        rank = (
            material_count * 1.0
            + source_count * 1.5
            + group.priority * 0.1
            + _recency_rank_boost(newest, moment=moment, window_hours=window_hours)
        )
        scored.append((rank, group))
    scored.sort(key=lambda row: row[0], reverse=True)

    # Starvation: short/thin window (below list_floor after carry) → widen once.
    # Midday often has 1–2 cards in 6h; old logic only widened on total empty.
    visible_budget = len(scored) + len(carryable_previous)
    if visible_budget < list_floor and window_hours < STARVATION_WINDOW_HOURS:
        starve_since = moment - timedelta(hours=STARVATION_WINDOW_HOURS)
        starve_min_m = min(min_materials, STARVATION_MIN_MATERIALS)
        starve_min_s = min(min_sources, STARVATION_MIN_SOURCES)
        existing_keys = [_group_claim_keys(g) for _, g in scored]
        for old in carryable_previous:
            existing_keys.append(member_claim_keys(old.member_refs, title=old.title))
        clusters = list(
            db.scalars(
                select(NewsCluster)
                .where(NewsCluster.created_at >= starve_since)
                .options(
                    joinedload(NewsCluster.raw_items).joinedload(RawItem.source),
                )
                .order_by(NewsCluster.priority_score.desc())
            ).unique()
        )
        groups = []
        skipped_sponsored_items = 0
        skipped_sponsored_clusters = 0
        for cluster in clusters:
            emb = _cluster_embedding(cluster)
            if not emb or not cluster.raw_items:
                continue
            clean_items = [
                item for item in cluster.raw_items if not _raw_item_is_sponsored(item)
            ]
            skipped_sponsored_items += len(cluster.raw_items) - len(clean_items)
            if not clean_items:
                skipped_sponsored_clusters += 1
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
            for item in clean_items:
                group.items.append(item)
                if item.title:
                    group.titles.append(item.title.strip())
                if item.source_id:
                    group.source_ids.add(item.source_id)
        starve_scored: list[tuple[float, _TopicGroup]] = []
        skipped_picked = 0
        skipped_stale = 0
        for group in groups:
            material_count = len(group.items)
            source_count = len(group.source_ids)
            if material_count < starve_min_m or source_count < starve_min_s:
                continue
            if _group_source_chars(group) < THEME_MIN_SOURCE_CHARS:
                skipped_thin += 1
                continue
            newest = _group_newest_at(group)
            if newest is None or newest < starve_since:
                skipped_stale += 1
                continue
            keys = _group_claim_keys(group)
            if _overlaps_claimed(keys, claimed):
                skipped_picked += 1
                continue
            if any(stories_overlap(keys, other) for other in existing_keys if other):
                continue
            rank = (
                material_count * 1.0
                + source_count * 1.5
                + group.priority * 0.1
                + _recency_rank_boost(
                    newest, moment=moment, window_hours=STARVATION_WINDOW_HOURS
                )
            )
            starve_scored.append((rank, group))
            existing_keys.append(keys)
        starve_scored.sort(key=lambda row: row[0], reverse=True)
        if not scored:
            scored = starve_scored
        else:
            # Pad thin short-window list; keep fresher short-window ranks first.
            scored = scored + starve_scored
            scored.sort(key=lambda row: row[0], reverse=True)
        since = starve_since
        window_hours = STARVATION_WINDOW_HOURS
        logger.info(
            "active_topics starvation_fill candidates=%s added=%s "
            "prior_visible=%s floor=%s window_h=%s min_materials=%s "
            "min_sources=%s clusters=%s",
            len(scored),
            len(starve_scored),
            visible_budget,
            list_floor,
            window_hours,
            starve_min_m,
            starve_min_s,
            len(clusters),
        )

    # One rewrite channel for the whole batch — LLM keys live only there.
    rewrite_channel = None
    rewrite_title_stub = None
    try:
        from common.grpc_client import build_rewrite_channel, rewrite_stub
        from common.settings import CommonSettings

        rewrite_channel = build_rewrite_channel(CommonSettings())
        rewrite_title_stub = rewrite_stub(rewrite_channel)
    except Exception as exc:
        logger.warning("active_topics title rewrite stub unavailable: %s", exc)

    try:
        return _finish_active_topic_snapshots(
            db,
            moment=moment,
            window_hours=window_hours,
            carry_hours=carry_hours,
            list_floor=list_floor,
            clusters=clusters,
            scored=scored,
            previous_active=previous_active,
            claimed=claimed,
            skipped_picked=skipped_picked,
            skipped_stale=skipped_stale,
            skipped_sponsored_items=skipped_sponsored_items,
            skipped_sponsored_clusters=skipped_sponsored_clusters,
            rewrite_title_stub=rewrite_title_stub,
            pick_retention=pick_retention,
        )
    finally:
        if rewrite_channel is not None:
            rewrite_channel.close()


def _finish_active_topic_snapshots(
    db: Session,
    *,
    moment: datetime,
    window_hours: int,
    carry_hours: int,
    list_floor: int,
    clusters: list,
    scored: list,
    previous_active: list[ActiveTopicSnapshot],
    claimed: list,
    skipped_picked: int,
    skipped_stale: int,
    skipped_sponsored_items: int,
    skipped_sponsored_clusters: int,
    rewrite_title_stub,
    pick_retention: int,
) -> list[ActiveTopicSnapshot]:
    from common.topic_title_ru import (
        cache_stats,
        ensure_ru_topic_title,
        is_predominantly_russian,
    )

    # Reuse RU titles from recent snapshots (same story) — avoid re-billing LLM hourly.
    prior_ru: list[tuple[set[str], str]] = []
    prior_since = moment - timedelta(hours=pick_retention)
    for old in db.scalars(
        select(ActiveTopicSnapshot).where(ActiveTopicSnapshot.created_at >= prior_since)
    ):
        if not is_predominantly_russian(old.title or ""):
            continue
        keys = member_claim_keys(old.member_refs, title=old.title)
        if keys:
            prior_ru.append((keys, old.title.strip()))

    drafted: list[ActiveTopicSnapshot] = []
    drafted_keys: list[set[str]] = []
    translated = 0
    reused = 0
    for rank, group in scored[:40]:
        # Dedupe member refs by raw_item id while keeping order.
        seen: set[str] = set()
        member_refs: list[dict] = []
        headlines: list[str] = []
        from common.source_quality import raw_item_rank_key

        for item in sorted(group.items, key=raw_item_rank_key, reverse=True):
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
                    "fetched_at": (
                        item.fetched_at.isoformat() if item.fetched_at is not None else None
                    ),
                    "published_at": (
                        item.published_at.isoformat()
                        if item.published_at is not None
                        else None
                    ),
                }
            )
            if item.title and item.title not in headlines:
                headlines.append(item.title)
        best_item = _best_title_item(group.items)
        best = (
            (best_item.title or "").strip()
            if best_item is not None
            else "Untitled topic"
        ) or "Untitled topic"
        source_lang = (best_item.language if best_item is not None else None) or None
        group_keys = member_claim_keys(member_refs, title=best)
        reuse = None
        for old_keys, old_ru in prior_ru:
            if stories_overlap(group_keys, old_keys):
                reuse = old_ru
                break
        before = best
        title_ru = ensure_ru_topic_title(
            best,
            reuse_ru=reuse,
            rewrite_stub=rewrite_title_stub,
            source_lang=source_lang,
        )
        if reuse and title_ru == reuse:
            reused += 1
        elif title_ru != before and is_predominantly_russian(title_ru):
            translated += 1
        row = ActiveTopicSnapshot(
            id=uuid.uuid4(),
            built_at=moment,
            window_hours=window_hours,
            # Card title for editors is RU; source headlines stay as-is.
            title=title_ru,
            score=float(rank),
            material_count=len(member_refs),
            source_count=len(group.source_ids),
            headlines=headlines[:8],
            member_refs=member_refs,
            status=ActiveTopicSnapshotStatus.ACTIVE,
        )
        drafted.append(row)
        drafted_keys.append(group_keys)

    # Pad thin lookbacks with still-fresh previous ACTIVE cards (not claimed,
    # not already in this batch) until list_floor or hard cap 40.
    carried = 0
    for old in previous_active:
        if len(drafted) >= list_floor or len(drafted) >= 40:
            break
        if _snapshot_looks_sponsored(db, old):
            continue
        if theme_member_source_chars(old.member_refs) < THEME_MIN_SOURCE_CHARS:
            continue
        keys = member_claim_keys(old.member_refs, title=old.title)
        if not keys:
            continue
        if _overlaps_claimed(keys, claimed):
            continue
        if any(stories_overlap(keys, other) for other in drafted_keys):
            continue
        clone = _clone_active_snapshot(old, moment=moment, window_hours=window_hours)
        # Pure Latin DE/EN only — do not re-wrap titles that already have Cyrillic.
        if _title_needs_ru(clone.title or ""):
            fixed = ensure_ru_topic_title(
                clone.title or "",
                rewrite_stub=rewrite_title_stub,
                source_lang=_snapshot_source_lang(old),
            )
            if fixed != clone.title:
                clone.title = fixed
                translated += 1
        drafted.append(clone)
        drafted_keys.append(keys)
        carried += 1

    if not drafted:
        # Thin/empty lookback — keep the current editor list, but still fix RU titles.
        kept = list(previous_active)
        for row in kept:
            if not _title_needs_ru(row.title or ""):
                continue
            fixed = ensure_ru_topic_title(
                row.title or "",
                rewrite_stub=rewrite_title_stub,
                source_lang=_snapshot_source_lang(row),
            )
            if fixed != row.title:
                row.title = fixed
                translated += 1
        logger.info(
            "active_topics empty_rebuild_kept_previous previous=%s window_h=%s "
            "clusters_scanned=%s skipped_picked=%s skipped_stale=%s "
            "title_translated=%s",
            len(kept),
            window_hours,
            len(clusters),
            skipped_picked,
            skipped_stale,
            translated,
        )
        return kept

    # Only unpicked cards roll forward; PICKED stay hidden until retention expires.
    db.execute(
        update(ActiveTopicSnapshot)
        .where(ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE)
        .values(status=ActiveTopicSnapshotStatus.SUPERSEDED)
    )

    created: list[ActiveTopicSnapshot] = []
    for row in drafted[:40]:
        db.add(row)
        created.append(row)

    db.flush()
    stats = cache_stats()
    logger.info(
        "active_topics built=%s carried=%s window_h=%s carry_h=%s floor=%s "
        "clusters_scanned=%s skipped_picked=%s skipped_stale=%s "
        "skipped_sponsored_items=%s skipped_sponsored_clusters=%s "
        "title_reused=%s title_translated=%s title_cache=%s",
        len(created),
        carried,
        window_hours,
        carry_hours,
        list_floor,
        len(clusters),
        skipped_picked,
        skipped_stale,
        skipped_sponsored_items,
        skipped_sponsored_clusters,
        reused,
        translated,
        stats,
    )
    return created


def should_auto_rebuild_empty_trends(db: Session, *, now: datetime | None = None) -> bool:
    """True when Trends list is empty and cooldown since last auto-rebuild elapsed."""
    moment = now or datetime.now(UTC)
    cooldown = max(
        30,
        int(get_setting(db, AUTO_REBUILD_COOLDOWN_KEY, DEFAULT_AUTO_REBUILD_COOLDOWN_SEC)),
    )
    raw = get_setting(db, LAST_AUTO_REBUILD_AT_KEY, "")
    if raw:
        try:
            last = datetime.fromisoformat(str(raw))
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            if moment - last < timedelta(seconds=cooldown):
                return False
        except ValueError:
            pass
    return True


def mark_auto_rebuild_started(db: Session, *, now: datetime | None = None) -> None:
    from db.app_settings import set_setting

    moment = now or datetime.now(UTC)
    set_setting(
        db,
        LAST_AUTO_REBUILD_AT_KEY,
        moment.isoformat(),
        description="Last empty-Trends auto-rebuild kick (UTC ISO).",
    )


def _parse_ref_timestamp(raw: object | None) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def snapshot_newest_at(row: ActiveTopicSnapshot) -> datetime | None:
    """Newest material timestamp for editor UI (from member_refs).

    Falls back to snapshot ``built_at`` when older cards lack per-item dates.
    """
    newest: datetime | None = None
    for ref in row.member_refs or []:
        if not isinstance(ref, dict):
            continue
        for key in ("fetched_at", "published_at"):
            ts = _parse_ref_timestamp(ref.get(key))
            if ts is not None and (newest is None or ts > newest):
                newest = ts
    if newest is not None:
        return newest
    built = getattr(row, "built_at", None)
    if isinstance(built, datetime):
        return built if built.tzinfo is not None else built.replace(tzinfo=UTC)
    return None


def _source_label_from_url(url: str) -> str:
    host = (urlparse(url).hostname or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def snapshot_sources(row: ActiveTopicSnapshot) -> list[dict[str, str | None]]:
    """Concrete article links for the Trends «Источники» column.

    One row per unique article URL (not per outlet): ``name`` is the RSS outlet,
    ``url`` is the material link editors open, ``title`` is the original headline.
    """
    out: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for ref in row.member_refs or []:
        if not isinstance(ref, dict):
            continue
        name = str(ref.get("source_name") or "").strip()
        url = str(ref.get("url") or "").strip()
        title = str(ref.get("title") or "").strip() or None
        source_id = ref.get("source_id")
        source_id_s = str(source_id).strip() if source_id else ""
        label = name or _source_label_from_url(url)
        if not label and not url:
            continue
        # Prefer article URL so two pieces from the same outlet stay distinct.
        key = (_normalize_url(url) if url else "") or source_id_s or label.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": label or "source",
                "url": url or None,
                "title": title,
                "source_id": source_id_s or None,
            }
        )
    return out


def list_active_topics(db: Session) -> tuple[datetime | None, int, list[ActiveTopicSnapshot]]:
    """ACTIVE cards for editors — also hide ones that overlap already-taken work.

    Covers legacy rows created before claim-on-enqueue: a DONE/queued job on an
    older snapshot UUID must still remove the same story from the live list.
    """
    rows = list(
        db.scalars(
            select(ActiveTopicSnapshot)
            .where(ActiveTopicSnapshot.status == ActiveTopicSnapshotStatus.ACTIVE)
            .order_by(ActiveTopicSnapshot.score.desc())
        )
    )
    if not rows:
        return None, DEFAULT_WINDOW_HOURS, []

    pick_retention = max(
        rows[0].window_hours or DEFAULT_WINDOW_HOURS,
        int(get_setting(db, PICK_RETENTION_HOURS_KEY, DEFAULT_PICK_RETENTION_HOURS)),
    )
    from common.topic_title_ru import ensure_ru_topic_title, is_predominantly_russian

    claimed = _claimed_story_key_sets(db, since=datetime.now(UTC) - timedelta(hours=pick_retention))
    visible: list[ActiveTopicSnapshot] = []
    hid = 0
    hid_sponsored = 0
    title_fixed = 0
    rewrite_channel = None
    rewrite_title_stub = None
    needs_ru = any(_title_needs_ru(row.title or "") for row in rows)
    if needs_ru:
        try:
            from common.grpc_client import build_rewrite_channel, rewrite_stub
            from common.settings import CommonSettings

            rewrite_channel = build_rewrite_channel(CommonSettings())
            rewrite_title_stub = rewrite_stub(rewrite_channel)
        except Exception as exc:
            logger.warning("active_topics list rewrite stub unavailable: %s", exc)
    try:
        for row in rows:
            if _snapshot_looks_sponsored(db, row):
                row.status = ActiveTopicSnapshotStatus.SUPERSEDED
                hid_sponsored += 1
                continue
            keys = member_claim_keys(row.member_refs, title=row.title)
            if claimed and keys and _overlaps_claimed(keys, claimed):
                row.status = ActiveTopicSnapshotStatus.PICKED
                hid += 1
                continue
            # Backfill RU for pure Latin cards — via rewrite when local keys absent.
            if _title_needs_ru(row.title or ""):
                fixed = ensure_ru_topic_title(
                    row.title or "",
                    rewrite_stub=rewrite_title_stub,
                    source_lang=_snapshot_source_lang(row),
                )
                if fixed != (row.title or "") and is_predominantly_russian(fixed):
                    row.title = fixed
                    title_fixed += 1
            visible.append(row)
        if hid or hid_sponsored or title_fixed:
            db.flush()
            logger.info(
                "active_topics list hid_claimed=%s hid_sponsored=%s title_fixed=%s remaining=%s",
                hid,
                hid_sponsored,
                title_fixed,
                len(visible),
            )
        return rows[0].built_at, rows[0].window_hours, visible
    finally:
        if rewrite_channel is not None:
            rewrite_channel.close()
