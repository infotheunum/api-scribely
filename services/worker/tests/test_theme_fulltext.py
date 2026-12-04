from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from db.enums import (
    ActiveTopicSnapshotStatus,
    SourceTier,
    SourceType,
    ThemeRewriteJobStatus,
    TopicStatus,
)
from db.models import ActiveTopicSnapshot, NewsCluster, RawItem, Source, ThemeRewriteJob
from worker_app.dispatch.theme_pipeline import (
    THEME_MIN_SOURCE_CHARS,
    _materialize_cluster_for_job,
    _resolve_theme_article_body,
)


def test_resolve_theme_article_body_fetches_when_thin(monkeypatch):
    monkeypatch.setattr(
        "worker_app.dispatch.theme_pipeline.fetch_full_text",
        lambda url: "Y" * (THEME_MIN_SOURCE_CHARS + 50),
    )
    body, full = _resolve_theme_article_body(
        url="https://example.com/a",
        body="short rss teaser",
        is_full_text=False,
    )
    assert full is True
    assert len(body) >= THEME_MIN_SOURCE_CHARS


def test_materialize_theme_fetches_and_dedupes(clean_db, monkeypatch):
    monkeypatch.setattr(
        "worker_app.dispatch.theme_pipeline.fetch_full_text",
        lambda url: f"FULLTEXT for {url} " + ("x" * THEME_MIN_SOURCE_CHARS),
    )
    source = Source(
        name="rss",
        url="https://example.com/feed",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    clean_db.add(source)
    clean_db.commit()

    cluster = NewsCluster(
        trace_id="t1",
        priority_score=1.0,
        topic_status=TopicStatus.IN_TOPIC,
    )
    clean_db.add(cluster)
    clean_db.commit()

    raw_ids = []
    for i, url in enumerate(
        (
            "https://example.com/story",
            "https://example.com/story",  # duplicate
            "https://example.com/other",
        )
    ):
        item = RawItem(
            source_id=source.id,
            external_id=f"e{i}",
            url=url,
            title=f"Title {i}",
            body="teaser only",
            language="en",
            trace_id=f"t{i}",
            cluster_id=cluster.id,
            is_full_text=False,
        )
        clean_db.add(item)
        clean_db.commit()
        raw_ids.append(item.id)

    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Theme",
        score=10.0,
        material_count=3,
        source_count=1,
        headlines=["Theme"],
        member_refs=[
            {
                "raw_item_id": str(raw_ids[0]),
                "url": "https://example.com/story",
                "title": "A",
                "language": "en",
            },
            {
                "raw_item_id": str(raw_ids[1]),
                "url": "https://example.com/story",
                "title": "A dup",
                "language": "en",
            },
            {
                "raw_item_id": str(raw_ids[2]),
                "url": "https://example.com/other",
                "title": "B",
                "language": "en",
            },
        ],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.commit()

    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        queued_at=datetime.now(UTC),
    )
    clean_db.add(job)
    clean_db.commit()

    out = _materialize_cluster_for_job(clean_db, job, topic)
    clean_db.commit()
    assert len(out.raw_items) == 2
    total = sum(len(i.body or "") for i in out.raw_items)
    assert total >= THEME_MIN_SOURCE_CHARS
    assert all(i.is_full_text for i in out.raw_items)


def test_materialize_theme_reuses_external_id_on_retry(clean_db, monkeypatch):
    """Same job id must not UniqueViolation on second materialize (Retry/requeue)."""
    monkeypatch.setattr(
        "worker_app.dispatch.theme_pipeline.fetch_full_text",
        lambda url: "y" * (THEME_MIN_SOURCE_CHARS + 50),
    )
    source = Source(
        name="rss-retry",
        url="https://example.com/feed-retry",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    clean_db.add(source)
    clean_db.commit()
    cluster = NewsCluster(
        trace_id="t-retry",
        priority_score=1.0,
        topic_status=TopicStatus.IN_TOPIC,
    )
    clean_db.add(cluster)
    clean_db.commit()
    item = RawItem(
        source_id=source.id,
        external_id="retry-src",
        url="https://example.com/retry-article",
        title="Retry me",
        body="x" * 100,
        language="en",
        trace_id="t-retry",
        cluster_id=cluster.id,
        is_full_text=False,
    )
    clean_db.add(item)
    clean_db.commit()
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Retry theme",
        score=1.0,
        material_count=1,
        source_count=1,
        headlines=["Retry me"],
        member_refs=[
            {
                "raw_item_id": str(item.id),
                "url": item.url,
                "title": item.title,
                "language": "en",
            }
        ],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.commit()
    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        queued_at=datetime.now(UTC),
    )
    clean_db.add(job)
    clean_db.commit()

    first = _materialize_cluster_for_job(clean_db, job, topic)
    clean_db.commit()
    first_ids = {i.id for i in first.raw_items}
    assert len(first_ids) == 1

    second = _materialize_cluster_for_job(clean_db, job, topic)
    clean_db.commit()
    second_ids = {i.id for i in second.raw_items}
    assert second_ids == first_ids


def test_materialize_theme_rejects_still_thin(clean_db, monkeypatch):
    monkeypatch.setattr(
        "worker_app.dispatch.theme_pipeline.fetch_full_text",
        lambda url: None,
    )
    source = Source(
        name="rss2",
        url="https://example.com/feed2",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    clean_db.add(source)
    clean_db.commit()
    cluster = NewsCluster(
        trace_id="t2",
        priority_score=1.0,
        topic_status=TopicStatus.IN_TOPIC,
    )
    clean_db.add(cluster)
    clean_db.commit()
    item = RawItem(
        source_id=source.id,
        external_id="thin",
        url="https://example.com/thin",
        title="Thin",
        body="tiny",
        language="en",
        trace_id="t2",
        cluster_id=cluster.id,
        is_full_text=False,
    )
    clean_db.add(item)
    clean_db.commit()
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Thin theme",
        score=1.0,
        material_count=1,
        source_count=1,
        headlines=["Thin"],
        member_refs=[
            {
                "raw_item_id": str(item.id),
                "url": item.url,
                "title": item.title,
                "language": "en",
            }
        ],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.commit()
    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        queued_at=datetime.now(UTC),
    )
    clean_db.add(job)
    clean_db.commit()

    with pytest.raises(ValueError, match="theme_sources_too_thin"):
        _materialize_cluster_for_job(clean_db, job, topic)
