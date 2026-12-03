"""Abandoned IN_FLIGHT theme jobs must return to QUEUED after restart / hang."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
from db.models import ActiveTopicSnapshot, ThemeRewriteJob
from worker_app.dispatch import theme_pipeline
from worker_app.dispatch.theme_pipeline import (
    DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES,
    expire_stale_theme_jobs,
)


def _topic(db) -> ActiveTopicSnapshot:
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="t",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=[],
        member_refs=[],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    db.add(topic)
    db.flush()
    return topic


def test_expire_requeues_stale_in_flight(clean_db, monkeypatch):
    boot = datetime.now(UTC) - timedelta(hours=1)
    monkeypatch.setattr(theme_pipeline, "_PROCESS_STARTED_AT", boot)

    topic = _topic(clean_db)
    stale = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.IN_FLIGHT,
        title="stuck musk",
        queued_at=boot + timedelta(minutes=1),
        # Started after boot but past in-process TTL.
        started_at=datetime.now(UTC) - timedelta(minutes=DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES + 5),
        error="previous hang",
    )
    fresh = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.IN_FLIGHT,
        title="still running",
        queued_at=datetime.now(UTC),
        started_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    clean_db.add_all([stale, fresh])
    clean_db.commit()

    changed, requeued = expire_stale_theme_jobs(clean_db)
    clean_db.commit()
    clean_db.refresh(stale)
    clean_db.refresh(fresh)

    assert changed == 1
    assert requeued == [stale]
    assert stale.status == ThemeRewriteJobStatus.QUEUED
    assert stale.started_at is None
    assert stale.error and "requeued_stale_in_flight" in stale.error
    assert fresh.status == ThemeRewriteJobStatus.IN_FLIGHT


def test_expire_requeues_in_flight_from_previous_process(clean_db, monkeypatch):
    """After redeploy, any IN_FLIGHT started before this process is orphaned."""
    boot = datetime.now(UTC)
    monkeypatch.setattr(theme_pipeline, "_PROCESS_STARTED_AT", boot)

    topic = _topic(clean_db)
    orphan = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.IN_FLIGHT,
        title="killed by deploy",
        queued_at=boot - timedelta(minutes=3),
        started_at=boot - timedelta(minutes=2),
    )
    clean_db.add(orphan)
    clean_db.commit()

    changed, requeued = expire_stale_theme_jobs(clean_db)
    clean_db.commit()
    clean_db.refresh(orphan)

    assert changed == 1
    assert requeued == [orphan]
    assert orphan.status == ThemeRewriteJobStatus.QUEUED
    assert orphan.error == "requeued_after_worker_restart"
