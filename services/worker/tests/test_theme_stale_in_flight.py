"""Abandoned IN_FLIGHT theme jobs must be failed so the queue unblocks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
from db.models import ActiveTopicSnapshot, ThemeRewriteJob
from worker_app.dispatch.theme_pipeline import (
    DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES,
    expire_stale_theme_jobs,
)


def test_expire_fails_stale_in_flight(clean_db):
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
    clean_db.add(topic)
    clean_db.flush()

    stale = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.IN_FLIGHT,
        title="stuck musk",
        queued_at=datetime.now(UTC) - timedelta(hours=2),
        started_at=datetime.now(UTC)
        - timedelta(minutes=DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES + 5),
    )
    fresh = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.IN_FLIGHT,
        title="still running",
        queued_at=datetime.now(UTC),
        started_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    clean_db.add_all([stale, fresh])
    clean_db.commit()

    changed, stale_jobs = expire_stale_theme_jobs(clean_db)
    clean_db.commit()
    clean_db.refresh(stale)
    clean_db.refresh(fresh)

    assert changed == 1
    assert stale_jobs == [stale]
    assert stale.status == ThemeRewriteJobStatus.FAILED
    assert stale.error and "stale_in_flight" in stale.error
    assert fresh.status == ThemeRewriteJobStatus.IN_FLIGHT
