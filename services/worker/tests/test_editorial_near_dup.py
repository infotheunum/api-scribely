from __future__ import annotations

from db.app_settings import set_setting
from db.enums import DraftStatus, QuarantineReason, SourceTier, SourceType, TopicStatus
from db.models import ClusterQuarantine, Draft, NewsCluster, RawItem, Source
from worker_app.dispatch.editorial_near_dup import (
    DEFAULT_THRESHOLD,
    ENABLED_KEY,
    THRESHOLD_KEY,
    find_editorial_near_duplicate,
)
from worker_app.dispatch.pipeline import run_dispatch_cycle


def test_editorial_near_dup_default_threshold_is_088():
    assert DEFAULT_THRESHOLD == 0.88


def _vec(*vals: float) -> list[float]:
    return list(vals)


def _source(db) -> Source:
    source = Source(
        name="near-dup",
        url="https://example.com/near-dup",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _cluster(db, source, *, embedding: list[float], score: float = 10.0) -> NewsCluster:
    cluster = NewsCluster(
        trace_id="t",
        priority_score=score,
        topic_status=TopicStatus.IN_TOPIC,
        embedding=embedding,
    )
    db.add(cluster)
    db.commit()
    db.add(
        RawItem(
            source_id=source.id,
            external_id=f"item-{cluster.id}",
            url=f"https://example.com/{cluster.id}",
            title="Headline",
            body="Body",
            language="en",
            trace_id="t",
            cluster_id=cluster.id,
            embedding=embedding,
        )
    )
    db.commit()
    db.refresh(cluster)
    return cluster


def test_find_editorial_near_duplicate_matches_recent_draft(clean_db):
    source = _source(clean_db)
    drafted = _cluster(clean_db, source, embedding=_vec(1.0, 0.0, 0.0), score=50)
    clean_db.add(Draft(cluster_id=drafted.id, trace_id="t", status=DraftStatus.READY_FOR_REVIEW))
    clean_db.commit()
    candidate = _cluster(clean_db, source, embedding=_vec(0.99, 0.1, 0.0), score=10)

    match = find_editorial_near_duplicate(clean_db, candidate)

    assert match is not None
    assert match.peer_cluster_id == drafted.id
    assert match.score >= 0.88


def test_find_editorial_near_duplicate_respects_disable_flag(clean_db):
    source = _source(clean_db)
    drafted = _cluster(clean_db, source, embedding=_vec(1.0, 0.0))
    clean_db.add(Draft(cluster_id=drafted.id, trace_id="t", status=DraftStatus.READY_FOR_REVIEW))
    clean_db.commit()
    candidate = _cluster(clean_db, source, embedding=_vec(1.0, 0.0))
    set_setting(clean_db, ENABLED_KEY, False)
    clean_db.commit()

    assert find_editorial_near_duplicate(clean_db, candidate) is None


def test_find_editorial_near_duplicate_below_threshold(clean_db):
    source = _source(clean_db)
    drafted = _cluster(clean_db, source, embedding=_vec(1.0, 0.0, 0.0))
    clean_db.add(Draft(cluster_id=drafted.id, trace_id="t", status=DraftStatus.READY_FOR_REVIEW))
    clean_db.commit()
    candidate = _cluster(clean_db, source, embedding=_vec(0.0, 1.0, 0.0))
    set_setting(clean_db, THRESHOLD_KEY, 0.95)
    clean_db.commit()

    assert find_editorial_near_duplicate(clean_db, candidate) is None


def test_dispatch_quarantines_editorial_near_duplicate(clean_db):
    from unittest.mock import MagicMock, patch

    source = _source(clean_db)
    drafted = _cluster(clean_db, source, embedding=_vec(1.0, 0.0, 0.0), score=1)
    clean_db.add(Draft(cluster_id=drafted.id, trace_id="t", status=DraftStatus.READY_FOR_REVIEW))
    clean_db.commit()
    candidate = _cluster(clean_db, source, embedding=_vec(0.995, 0.05, 0.0), score=99)

    stub = MagicMock()
    with (
        patch("worker_app.dispatch.pipeline.rewrite_stub", return_value=stub),
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats == {"dispatched": 0, "failed": 0}
    assert stub.EnrichCluster.call_count == 0
    row = clean_db.query(ClusterQuarantine).filter_by(cluster_id=candidate.id).one()
    assert row.reason == QuarantineReason.EDITORIAL_NEAR_DUPLICATE
    assert "editorial near-dup" in row.evidence
