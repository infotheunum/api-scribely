from __future__ import annotations

import pytest
from common.active_topics import (
    build_active_topic_snapshots,
    claim_active_topic,
    list_active_topics,
    restore_active_topic_to_list,
)
from db.enums import ActiveTopicSnapshotStatus, SourceTier, SourceType, TopicStatus
from db.models import NewsCluster, RawItem, Source
from worker_app.dispatch.theme_pipeline import (
    enqueue_theme_rewrite,
    enqueue_theme_rewrite_retry,
)


def _add_sources(db, *, prefix: str, count: int = 3) -> list[Source]:
    sources: list[Source] = []
    for i in range(count):
        source = Source(
            name=f"{prefix}-src-{i}",
            url=f"https://example.com/{prefix}/{i}",
            type=SourceType.RSS,
            tier=SourceTier.TIER_1,
            language="en",
        )
        db.add(source)
        sources.append(source)
    db.commit()
    return sources


def _add_clusters(db, *, sources: list[Source], prefix: str, emb: list[float]) -> None:
    for i, source in enumerate(sources):
        cluster = NewsCluster(
            trace_id=f"{prefix}-t{i}",
            priority_score=5.0,
            topic_status=TopicStatus.IN_TOPIC,
            embedding=emb,
        )
        db.add(cluster)
        db.commit()
        db.add(
            RawItem(
                source_id=source.id,
                external_id=f"{prefix}-ext-{i}",
                url=f"https://example.com/{prefix}/a/{i}",
                title=f"{prefix} Shared story angle {i}",
                body="x" * 400,
                language="en",
                trace_id=f"{prefix}-t{i}",
                cluster_id=cluster.id,
                embedding=emb,
                is_full_text=True,
            )
        )
        db.commit()


def test_build_active_topics_counts_materials_and_sources(clean_db, monkeypatch):
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    sources = _add_sources(clean_db, prefix="a")
    # Unit embedding so cosine merge fires across the three clusters.
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="a", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(rows) >= 1
    top = rows[0]
    assert top.material_count >= 3
    assert top.source_count >= 3
    assert top.status == ActiveTopicSnapshotStatus.ACTIVE
    assert top.title.startswith("Тема:")

    built_at, window, listed = list_active_topics(clean_db)
    assert built_at is not None
    assert window == 3
    assert listed


def test_best_title_prefers_russian_among_mixed(clean_db, monkeypatch):
    from common.active_topics import _best_title
    from sqlalchemy import select

    # No network — if EN wins somehow, translate would still run.
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: title,
    )
    sources = _add_sources(clean_db, prefix="mix", count=2)
    emb = [1.0] + [0.0] * 15
    cluster = NewsCluster(
        trace_id="mix-t0",
        priority_score=5.0,
        topic_status=TopicStatus.IN_TOPIC,
        embedding=emb,
    )
    clean_db.add(cluster)
    clean_db.commit()
    clean_db.add(
        RawItem(
            source_id=sources[0].id,
            external_id="mix-en",
            url="https://example.com/mix/en",
            title="Coinbase calls Code Red on quantum",
            body="x" * 400,
            language="en",
            trace_id="mix-t0",
            cluster_id=cluster.id,
            embedding=emb,
            is_full_text=True,
        )
    )
    clean_db.add(
        RawItem(
            source_id=sources[1].id,
            external_id="mix-ru",
            url="https://example.com/mix/ru",
            title="Coinbase объявил Code Red по квантовой защите",
            body="y" * 200,
            language="ru",
            trace_id="mix-t0",
            cluster_id=cluster.id,
            embedding=emb,
            is_full_text=False,
        )
    )
    clean_db.commit()
    items = list(clean_db.scalars(select(RawItem).where(RawItem.cluster_id == cluster.id)))
    assert "объявил" in _best_title(items)


def test_claim_hides_topic_from_list_and_blocks_double_claim(clean_db):
    sources = _add_sources(clean_db, prefix="claim")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="claim", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    topic = rows[0]

    claim_active_topic(clean_db, topic)
    clean_db.commit()
    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.PICKED

    _, _, listed = list_active_topics(clean_db)
    assert all(row.id != topic.id for row in listed)

    with pytest.raises(ValueError, match="active_topic_already_picked"):
        claim_active_topic(clean_db, topic)


def test_enqueue_claims_topic_and_rebuild_skips_overlap(clean_db):
    sources = _add_sources(clean_db, prefix="pick")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="pick", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    topic = rows[0]
    topic_id = topic.id

    job = enqueue_theme_rewrite(clean_db, active_topic_id=topic_id, queued_by="editor")
    clean_db.commit()
    assert job.active_topic_id == topic_id

    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.PICKED

    _, _, listed = list_active_topics(clean_db)
    assert listed == []

    with pytest.raises(ValueError, match="active_topic_already_picked"):
        enqueue_theme_rewrite(clean_db, active_topic_id=topic_id)

    # Same underlying clusters must not reappear as a new ACTIVE card.
    rebuilt = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert rebuilt == []
    _, _, listed_after = list_active_topics(clean_db)
    assert listed_after == []


def test_list_hides_legacy_active_overlapping_done_job(clean_db):
    """Pre-claim snapshots stay ACTIVE; list must still hide after a DONE job."""
    from datetime import UTC, datetime

    from db.enums import ThemeRewriteJobStatus
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob

    sources = _add_sources(clean_db, prefix="legacy")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="legacy", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    old = rows[0]
    # Simulate pre-fix enqueue: job exists, snapshot never claimed.
    clean_db.add(
        ThemeRewriteJob(
            active_topic_id=old.id,
            status=ThemeRewriteJobStatus.DONE,
            title=old.title,
            queued_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
    )
    clean_db.commit()

    # Hourly rebuild would supersede + recreate; leave a fresh ACTIVE twin.
    twin = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title=old.title,
        score=old.score,
        material_count=old.material_count,
        source_count=old.source_count,
        headlines=list(old.headlines or []),
        member_refs=list(old.member_refs or []),
        status=ActiveTopicSnapshotStatus.ACTIVE,
    )
    old.status = ActiveTopicSnapshotStatus.SUPERSEDED
    clean_db.add(twin)
    clean_db.commit()

    _, _, listed = list_active_topics(clean_db)
    clean_db.commit()
    assert listed == []
    clean_db.refresh(twin)
    assert twin.status == ActiveTopicSnapshotStatus.PICKED


def test_fresher_story_ranks_above_stale_volume(clean_db, monkeypatch):
    """Hourly list should prefer a fresh thin story over an aging fat one."""
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    sources_old = _add_sources(clean_db, prefix="old", count=4)
    sources_new = _add_sources(clean_db, prefix="new", count=3)
    emb_old = [1.0] + [0.0] * 15
    emb_new = [0.0, 1.0] + [0.0] * 14
    moment = datetime.now(UTC)
    _add_clusters(clean_db, sources=sources_old, prefix="old", emb=emb_old)
    _add_clusters(clean_db, sources=sources_new, prefix="new", emb=emb_new)
    # Age the high-volume story; keep the other fresh.
    from db.models import RawItem
    from sqlalchemy import select

    # Both inside the 3h lookback; older-in-window should rank below freshest.
    for item in clean_db.scalars(select(RawItem).where(RawItem.external_id.like("old-%"))):
        item.fetched_at = moment - timedelta(hours=2, minutes=30)
    for item in clean_db.scalars(select(RawItem).where(RawItem.external_id.like("new-%"))):
        item.fetched_at = moment - timedelta(minutes=5)
    clean_db.commit()

    rows = build_active_topic_snapshots(clean_db, now=moment)
    clean_db.commit()
    assert len(rows) >= 2
    assert rows[0].title.startswith("Тема: new")


def test_rebuild_keeps_unrelated_topic_after_pick(clean_db):
    sources_a = _add_sources(clean_db, prefix="ax")
    sources_b = _add_sources(clean_db, prefix="bx")
    emb_a = [1.0] + [0.0] * 15
    emb_b = [0.0, 1.0] + [0.0] * 14
    _add_clusters(clean_db, sources=sources_a, prefix="ax", emb=emb_a)
    _add_clusters(clean_db, sources=sources_b, prefix="bx", emb=emb_b)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(rows) == 2

    picked = rows[0]
    enqueue_theme_rewrite(clean_db, active_topic_id=picked.id)
    clean_db.commit()

    rebuilt = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(rebuilt) == 1
    assert rebuilt[0].id != picked.id
    _, _, listed = list_active_topics(clean_db)
    assert len(listed) == 1
    assert listed[0].id != picked.id


def _add_named_clusters(
    db,
    *,
    sources: list[Source],
    prefix: str,
    emb: list[float],
    title: str,
    url_host: str,
) -> None:
    """Orthogonal clusters with a shared story title (jaccard≈0, tokens overlap)."""
    for i, source in enumerate(sources):
        cluster = NewsCluster(
            trace_id=f"{prefix}-t{i}",
            priority_score=5.0,
            topic_status=TopicStatus.IN_TOPIC,
            embedding=emb,
        )
        db.add(cluster)
        db.commit()
        db.add(
            RawItem(
                source_id=source.id,
                external_id=f"{prefix}-ext-{i}",
                url=f"https://{url_host}/{prefix}/{i}",
                title=f"{title} ({prefix}-{i})",
                body="x" * 400,
                language="en",
                trace_id=f"{prefix}-t{i}",
                cluster_id=cluster.id,
                embedding=emb,
                is_full_text=True,
            )
        )
        db.commit()


def test_claim_picks_same_story_sibling_with_different_clusters(clean_db):
    """Aikido-style: two cards, jaccard 0 on clusters, same funding story."""
    sources_a = _add_sources(clean_db, prefix="aik_a")
    sources_b = _add_sources(clean_db, prefix="aik_b")
    emb_a = [1.0] + [0.0] * 15
    emb_b = [0.0, 1.0] + [0.0] * 14
    _add_named_clusters(
        clean_db,
        sources=sources_a,
        prefix="aik_a",
        emb=emb_a,
        title="Aikido Security raises $370 million at $4 billion valuation",
        url_host="techcrunch.com",
    )
    _add_named_clusters(
        clean_db,
        sources=sources_b,
        prefix="aik_b",
        emb=emb_b,
        title="Aikido Security привлекла $370 млн при оценке в $4 млрд",
        url_host="tech.eu",
    )

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(rows) == 2

    first, second = rows[0], rows[1]
    claim_active_topic(clean_db, first)
    clean_db.commit()
    clean_db.refresh(first)
    clean_db.refresh(second)
    assert first.status == ActiveTopicSnapshotStatus.PICKED
    assert second.status == ActiveTopicSnapshotStatus.PICKED

    _, _, listed = list_active_topics(clean_db)
    assert listed == []

    with pytest.raises(ValueError, match="active_topic_same_story_already_taken"):
        # Simulate a leftover ACTIVE twin that slipped past sibling pick.
        second.status = ActiveTopicSnapshotStatus.ACTIVE
        clean_db.flush()
        claim_active_topic(clean_db, second)

    # Put the twin back to PICKED (as claim-on-enqueue would) before rebuild.
    second.status = ActiveTopicSnapshotStatus.PICKED
    clean_db.flush()

    rebuilt = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert rebuilt == []
    _, _, listed_after = list_active_topics(clean_db)
    assert listed_after == []


def test_restore_after_failed_job_returns_topic_to_list(clean_db):
    from datetime import UTC, datetime

    from db.enums import ThemeRewriteJobStatus

    sources = _add_sources(clean_db, prefix="restore")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="restore", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    topic = rows[0]
    job = enqueue_theme_rewrite(clean_db, active_topic_id=topic.id, queued_by="editor")
    clean_db.commit()

    with pytest.raises(ValueError, match="active_topic_already_queued"):
        restore_active_topic_to_list(clean_db, topic)

    job.status = ThemeRewriteJobStatus.FAILED
    job.error = "boom"
    job.finished_at = datetime.now(UTC)
    clean_db.commit()

    restore_active_topic_to_list(clean_db, topic)
    clean_db.commit()
    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.ACTIVE

    _, _, listed = list_active_topics(clean_db)
    assert any(row.id == topic.id for row in listed)


def test_dismiss_active_topic_hides_without_job(clean_db):
    from common.active_topics import dismiss_active_topic
    from db.models import ThemeRewriteJob
    from sqlalchemy import select

    sources = _add_sources(clean_db, prefix="dismiss")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="dismiss", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    topic = rows[0]

    dismiss_active_topic(clean_db, topic)
    clean_db.commit()
    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.PICKED

    _, _, listed = list_active_topics(clean_db)
    assert all(row.id != topic.id for row in listed)
    assert clean_db.scalar(select(ThemeRewriteJob).limit(1)) is None

    # Idempotent second dismiss.
    dismiss_active_topic(clean_db, topic)
    clean_db.commit()
    assert topic.status == ActiveTopicSnapshotStatus.PICKED


def test_retry_after_failed_job_keeps_picked_and_enqueues(clean_db):
    from datetime import UTC, datetime

    from db.enums import ThemeRewriteJobStatus

    sources = _add_sources(clean_db, prefix="retry")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="retry", emb=emb)

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    topic = rows[0]
    first = enqueue_theme_rewrite(
        clean_db,
        active_topic_id=topic.id,
        queued_by="editor",
        llm_model="gpt-4.1-mini",
        angle="first-angle",
    )
    clean_db.commit()

    # Retry while still QUEUED returns the same job (idempotent Повторить).
    again = enqueue_theme_rewrite_retry(clean_db, active_topic_id=topic.id)
    assert again.id == first.id

    first.status = ThemeRewriteJobStatus.FAILED
    first.error = "timeout"
    first.finished_at = datetime.now(UTC)
    clean_db.commit()

    retry = enqueue_theme_rewrite_retry(
        clean_db,
        active_topic_id=topic.id,
        queued_by="editor-retry",
    )
    clean_db.commit()
    clean_db.refresh(topic)

    assert topic.status == ActiveTopicSnapshotStatus.PICKED
    assert retry.id != first.id
    assert retry.status == ThemeRewriteJobStatus.QUEUED
    assert retry.angle == "first-angle"
    assert retry.llm_model == "gpt-4.1-mini"
    assert retry.queued_by == "editor-retry"

    with pytest.raises(ValueError, match="active_topic_already_picked"):
        enqueue_theme_rewrite(clean_db, active_topic_id=topic.id)


def test_starvation_fill_widens_window_when_short_lookback_empty(clean_db, monkeypatch):
    """If the default window is empty, rebuild once from starvation lookback."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    # Avoid gRPC hop in unit tests.
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_via_rewrite",
        lambda title, **_k: f"Тема: {title}",
    )
    sources = _add_sources(clean_db, prefix="starve", count=2)
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="starve", emb=emb)
    moment = datetime.now(UTC)
    # Outside default 6h window, inside 18h starvation window.
    for cluster in clean_db.scalars(select(NewsCluster)):
        cluster.created_at = moment - timedelta(hours=8)
    for item in clean_db.scalars(select(RawItem)):
        item.fetched_at = moment - timedelta(hours=8)
    clean_db.commit()

    rows = build_active_topic_snapshots(clean_db, now=moment)
    clean_db.commit()
    assert len(rows) >= 1
    assert rows[0].window_hours == 18
    assert rows[0].title.startswith("Тема:")


def test_starvation_runs_when_previous_active_are_all_claimed(clean_db, monkeypatch):
    """Claimed ACTIVE twins must not block starvation fill."""
    import uuid
    from datetime import UTC, datetime, timedelta

    from db.enums import ActiveTopicSnapshotStatus
    from db.models import ActiveTopicSnapshot
    from sqlalchemy import select

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_via_rewrite",
        lambda title, **_k: f"Тема: {title}",
    )
    sources = _add_sources(clean_db, prefix="claimstarve", count=2)
    emb = [0.0, 1.0] + [0.0] * 14
    _add_clusters(clean_db, sources=sources, prefix="claimstarve", emb=emb)
    moment = datetime.now(UTC)
    for cluster in clean_db.scalars(select(NewsCluster)):
        cluster.created_at = moment - timedelta(hours=8)
    for item in clean_db.scalars(select(RawItem)):
        item.fetched_at = moment - timedelta(hours=8)

    # Claimed twin: ACTIVE would be hidden on list → not carryable → must starve.
    claimed_raw = str(uuid.uuid4())
    claimed_refs = [{"raw_item_id": claimed_raw, "url": "https://x.example/old"}]
    clean_db.add(
        ActiveTopicSnapshot(
            built_at=moment - timedelta(hours=1),
            window_hours=3,
            title="Уже взятая тема",
            score=9.0,
            material_count=3,
            source_count=2,
            headlines=["Уже взятая тема"],
            member_refs=claimed_refs,
            status=ActiveTopicSnapshotStatus.ACTIVE,
            created_at=moment - timedelta(hours=1),
        )
    )
    clean_db.add(
        ActiveTopicSnapshot(
            built_at=moment - timedelta(hours=1),
            window_hours=3,
            title="Уже взятая тема",
            score=9.0,
            material_count=3,
            source_count=2,
            headlines=["Уже взятая тема"],
            member_refs=claimed_refs,
            status=ActiveTopicSnapshotStatus.PICKED,
            created_at=moment - timedelta(hours=1),
        )
    )
    clean_db.commit()

    rows = build_active_topic_snapshots(clean_db, now=moment)
    clean_db.commit()
    assert len(rows) >= 1
    assert any(r.window_hours == 18 for r in rows)


def test_list_backfills_german_title_to_russian(clean_db, monkeypatch):
    """Latin (DE/EN) ACTIVE titles must become RU on list, not wait for rebuild."""
    import uuid
    from datetime import UTC, datetime

    from db.models import ActiveTopicSnapshot

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: "DAX снижается на открытии — данные по занятости в США",
    )
    row = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=3,
        title="Dax aktuell: Dax verliert zu Handelsbeginn – US-Jobdaten im Fokus",
        score=10.0,
        material_count=3,
        source_count=3,
        headlines=["Dax aktuell: Dax verliert zu Handelsbeginn – US-Jobdaten im Fokus"],
        member_refs=[
            {
                "raw_item_id": str(uuid.uuid4()),
                "url": "https://example.com/dax",
                "title": "Dax aktuell",
            }
        ],
        status=ActiveTopicSnapshotStatus.ACTIVE,
    )
    clean_db.add(row)
    clean_db.commit()

    _, _, listed = list_active_topics(clean_db)
    clean_db.commit()
    assert len(listed) == 1
    assert listed[0].title.startswith("DAX снижается")
    clean_db.refresh(row)
    assert row.title.startswith("DAX снижается")


def test_sponsored_materials_never_become_trends(clean_db, monkeypatch):
    """Sponsored / partner articles must not appear as Trends cards."""
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    sources = _add_sources(clean_db, prefix="ads")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="ads", emb=emb)
    from sqlalchemy import select

    for item in clean_db.scalars(select(RawItem)):
        item.body = (
            "[COMPLIANCE: sponsored_or_partner — «Sponsored»]\n\n" + (item.body or "")
        )
    clean_db.commit()

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert rows == []
    _, _, listed = list_active_topics(clean_db)
    assert listed == []


def test_empty_rebuild_carries_previous_active(clean_db, monkeypatch):
    """Quiet lookback must re-emit previous ACTIVE cards instead of wiping Trends."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    sources = _add_sources(clean_db, prefix="keep")
    emb = [1.0] + [0.0] * 15
    _add_clusters(clean_db, sources=sources, prefix="keep", emb=emb)

    first = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(first) >= 1
    titles = {row.title for row in first}
    first_ids = {row.id for row in first}

    # Age beyond starvation lookback so only carry/keep can restore Trends.
    moment = datetime.now(UTC)
    for cluster in clean_db.scalars(select(NewsCluster)):
        cluster.created_at = moment - timedelta(hours=20)
    for item in clean_db.scalars(select(RawItem)):
        item.fetched_at = moment - timedelta(hours=20)
    clean_db.commit()

    second = build_active_topic_snapshots(clean_db, now=moment)
    clean_db.commit()
    assert {row.title for row in second} == titles
    assert all(row.id not in first_ids for row in second)
    assert all(row.status == ActiveTopicSnapshotStatus.ACTIVE for row in second)
    _, _, listed = list_active_topics(clean_db)
    assert {row.title for row in listed} == titles


def test_thin_rebuild_carries_previous_until_floor(clean_db, monkeypatch):
    """When lookback yields few stories, previous ACTIVE pad the list."""
    from datetime import UTC, datetime, timedelta

    from common.active_topics import LIST_FLOOR_KEY
    from db.app_settings import set_setting
    from sqlalchemy import select

    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: f"Тема: {title}",
    )
    set_setting(clean_db, LIST_FLOOR_KEY, 2, description="test floor")
    clean_db.commit()

    sources_a = _add_sources(clean_db, prefix="ca")
    sources_b = _add_sources(clean_db, prefix="cb")
    emb_a = [1.0] + [0.0] * 15
    emb_b = [0.0, 1.0] + [0.0] * 14
    _add_clusters(clean_db, sources=sources_a, prefix="ca", emb=emb_a)
    _add_clusters(clean_db, sources=sources_b, prefix="cb", emb=emb_b)

    first = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(first) == 2
    titles_first = {row.title for row in first}

    # Drop story B beyond starvation lookback; keep A fresh → carry B.
    moment = datetime.now(UTC)
    for item in clean_db.scalars(select(RawItem).where(RawItem.external_id.like("cb-%"))):
        item.fetched_at = moment - timedelta(hours=20)
    for cluster in clean_db.scalars(select(NewsCluster).where(NewsCluster.trace_id.like("cb-%"))):
        cluster.created_at = moment - timedelta(hours=20)
    clean_db.commit()

    rebuilt = build_active_topic_snapshots(clean_db, now=moment)
    clean_db.commit()
    assert len(rebuilt) == 2
    assert {row.title for row in rebuilt} == titles_first
    # Fresh rebuild always mints new snapshot ids when it writes.
    assert all(row.id not in {r.id for r in first} for row in rebuilt)
