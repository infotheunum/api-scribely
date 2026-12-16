from __future__ import annotations

from datetime import UTC, datetime, timedelta

from db.app_settings import set_setting
from db.enums import DraftStatus, SourceTier, SourceType, ThemeRewriteJobStatus
from db.models import (
    ActiveTopicSnapshot,
    Draft,
    NewsCluster,
    RawItem,
    Source,
    ThemeRewriteJob,
)
from sqlalchemy import select
from worker_app.lifecycle.data_purge import run_data_purge_cycle


def _source(db) -> Source:
    source = Source(
        name="s",
        url="https://example.com/feed",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _cluster(db, *, created_at: datetime, embedding: list[float] | None = None) -> NewsCluster:
    cluster = NewsCluster(trace_id="t", embedding=embedding)
    db.add(cluster)
    db.commit()
    db.execute(
        NewsCluster.__table__.update()
        .where(NewsCluster.id == cluster.id)
        .values(created_at=created_at)
    )
    db.commit()
    db.refresh(cluster)
    return cluster


def _raw(
    db,
    source: Source,
    *,
    fetched_at: datetime,
    cluster_id=None,
    embedding: list[float] | None = None,
    external_id: str = "x",
) -> RawItem:
    item = RawItem(
        source_id=source.id,
        external_id=external_id,
        url=f"https://example.com/{external_id}",
        title="t",
        language="en",
        trace_id="t",
        cluster_id=cluster_id,
        embedding=embedding,
    )
    db.add(item)
    db.commit()
    db.execute(
        RawItem.__table__.update().where(RawItem.id == item.id).values(fetched_at=fetched_at)
    )
    db.commit()
    db.refresh(item)
    return item


def test_purge_deletes_old_raw_and_orphan_cluster(clean_db):
    source = _source(clean_db)
    old_cluster = _cluster(clean_db, created_at=datetime.now(UTC) - timedelta(days=10))
    old_raw = _raw(
        clean_db,
        source,
        fetched_at=datetime.now(UTC) - timedelta(days=10),
        cluster_id=old_cluster.id,
        external_id="old",
    )
    fresh_cluster = _cluster(clean_db, created_at=datetime.now(UTC) - timedelta(hours=1))
    fresh_raw = _raw(
        clean_db,
        source,
        fetched_at=datetime.now(UTC) - timedelta(hours=1),
        cluster_id=fresh_cluster.id,
        external_id="fresh",
    )

    stats = run_data_purge_cycle(clean_db)

    assert stats["raw_items"] == 1
    assert stats["clusters"] == 1
    assert clean_db.get(RawItem, old_raw.id) is None
    assert clean_db.get(NewsCluster, old_cluster.id) is None
    assert clean_db.get(RawItem, fresh_raw.id) is not None
    assert clean_db.get(NewsCluster, fresh_cluster.id) is not None


def test_purge_keeps_cluster_with_draft(clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, created_at=datetime.now(UTC) - timedelta(days=30))
    _raw(
        clean_db,
        source,
        fetched_at=datetime.now(UTC) - timedelta(days=30),
        cluster_id=cluster.id,
        external_id="drafted",
    )
    draft = Draft(
        cluster_id=cluster.id,
        title_en="x",
        body_en="x" * 150,
        title_ru="y",
        body_ru="y" * 150,
        trace_id="t",
        status=DraftStatus.READY_FOR_REVIEW,
    )
    clean_db.add(draft)
    clean_db.commit()

    stats = run_data_purge_cycle(clean_db)

    assert stats["clusters"] == 0
    assert clean_db.get(NewsCluster, cluster.id) is not None
    # Raw kept so regenerate / source comparison still works for the draft.
    assert clean_db.scalar(select(RawItem).where(RawItem.cluster_id == cluster.id)) is not None


def test_purge_keeps_cluster_with_queued_theme_job(clean_db):
    cluster = _cluster(clean_db, created_at=datetime.now(UTC) - timedelta(days=30))
    snap = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        title="t",
        member_refs=[],
        material_count=1,
        source_count=1,
    )
    clean_db.add(snap)
    clean_db.commit()
    clean_db.refresh(snap)
    job = ThemeRewriteJob(
        active_topic_id=snap.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title="t",
        cluster_id=cluster.id,
    )
    clean_db.add(job)
    clean_db.commit()

    stats = run_data_purge_cycle(clean_db)
    assert stats["clusters"] == 0
    assert clean_db.get(NewsCluster, cluster.id) is not None


def test_purge_nulls_stale_embeddings_but_keeps_recent_draft_vectors(clean_db):
    source = _source(clean_db)
    vec = [0.1, 0.2]
    stale = _cluster(
        clean_db,
        created_at=datetime.now(UTC) - timedelta(hours=100),
        embedding=vec,
    )
    _raw(
        clean_db,
        source,
        fetched_at=datetime.now(UTC) - timedelta(hours=100),
        cluster_id=stale.id,
        embedding=vec,
        external_id="stale-emb",
    )
    recent_draft_cluster = _cluster(
        clean_db,
        created_at=datetime.now(UTC) - timedelta(hours=100),
        embedding=vec,
    )
    draft = Draft(
        cluster_id=recent_draft_cluster.id,
        title_en="x",
        body_en="x" * 150,
        title_ru="y",
        body_ru="y" * 150,
        trace_id="t",
        status=DraftStatus.READY_FOR_REVIEW,
    )
    clean_db.add(draft)
    clean_db.commit()
    clean_db.execute(
        Draft.__table__.update()
        .where(Draft.id == draft.id)
        .values(created_at=datetime.now(UTC) - timedelta(hours=10))
    )
    clean_db.commit()

    stats = run_data_purge_cycle(clean_db)

    assert stats["embeddings_cleared"] >= 1
    clean_db.refresh(stale)
    clean_db.refresh(recent_draft_cluster)
    assert stale.embedding is None
    assert recent_draft_cluster.embedding == vec


def test_purge_can_be_disabled(clean_db):
    source = _source(clean_db)
    _raw(
        clean_db,
        source,
        fetched_at=datetime.now(UTC) - timedelta(days=30),
        external_id="keep",
    )
    set_setting(clean_db, "lifecycle.data_purge_enabled", False)
    clean_db.commit()

    stats = run_data_purge_cycle(clean_db)
    assert stats.get("skipped") is True
    assert clean_db.scalar(select(RawItem.id)) is not None
