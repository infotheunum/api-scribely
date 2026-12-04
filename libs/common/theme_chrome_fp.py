"""Dismiss theme jobs that failed on site-chrome / wording false positives."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
from db.models import ActiveTopicSnapshot, ThemeRewriteJob
from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

DISMISS_REASON = "dismissed: chrome_sponsor_false_positive"
SUPERSEDED_BY_RETRY = "superseded_by_retry"

# LLM / probe wording from nav chrome and over-broad text markers (Dec 2026).
_CHROME_FP_ERROR = re.compile(
    r"(?is)(?:"
    r"page is labeled:\s*[«\"']?Partner Content|"
    r"TechCrunch page is labeled|"
    r"Al Jazeera\s+(?:помечено|source is marked)|"
    r"помечено как\s*[«\"']Sponsored|"
    r"marked as\s*[«\"']Sponsored|"
    r"is marked\s*[«\"']Sponsored|"
    r"sponsored/partner source marker\s*[«\"'](?:Sponsored|Partner Content|in partnership with)"
    r")"
)


def is_chrome_sponsor_false_positive_error(error: str | None) -> bool:
    if not error:
        return False
    return _CHROME_FP_ERROR.search(error) is not None


def is_dismissed_theme_job_error(error: str | None) -> bool:
    raw = error or ""
    return raw.startswith("dismissed:") or raw == SUPERSEDED_BY_RETRY


def supersede_older_terminal_theme_jobs(db: Session, *, topic_id, keep_job_id) -> int:
    """Hide prior FAILED/CANCELLED/EXPIRED rows after a fresh Retry enqueue."""
    now = datetime.now(UTC)
    n = 0
    for job in db.scalars(
        select(ThemeRewriteJob).where(
            ThemeRewriteJob.active_topic_id == topic_id,
            ThemeRewriteJob.id != keep_job_id,
            ThemeRewriteJob.status.in_(
                (
                    ThemeRewriteJobStatus.FAILED,
                    ThemeRewriteJobStatus.CANCELLED,
                    ThemeRewriteJobStatus.EXPIRED,
                )
            ),
        )
    ):
        if is_dismissed_theme_job_error(job.error):
            continue
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.error = SUPERSEDED_BY_RETRY
        job.finished_at = job.finished_at or now
        n += 1
    if n:
        db.flush()
        logger.info(
            "theme jobs superseded_by_retry topic=%s n=%s keep=%s",
            topic_id,
            n,
            keep_job_id,
        )
    return n


def dismiss_chrome_sponsor_false_positive_jobs(
    db: Session, *, lookback_hours: int = 48
) -> list[ThemeRewriteJob]:
    """Cancel chrome-FP failures and return their topics to the Trends list."""
    since = datetime.now(UTC) - timedelta(hours=max(1, lookback_hours))
    rows = list(
        db.scalars(
            select(ThemeRewriteJob).where(
                ThemeRewriteJob.status == ThemeRewriteJobStatus.FAILED,
                ThemeRewriteJob.queued_at >= since,
            )
        )
    )
    dismissed: list[ThemeRewriteJob] = []
    for job in rows:
        if not is_chrome_sponsor_false_positive_error(job.error):
            continue
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.error = DISMISS_REASON
        job.finished_at = datetime.now(UTC)
        dismissed.append(job)
        topic = db.get(ActiveTopicSnapshot, job.active_topic_id) if job.active_topic_id else None
        if topic is not None and topic.status == ActiveTopicSnapshotStatus.PICKED:
            live = db.scalar(
                select(ThemeRewriteJob.id)
                .where(
                    ThemeRewriteJob.active_topic_id == topic.id,
                    ThemeRewriteJob.status.in_(
                        (ThemeRewriteJobStatus.QUEUED, ThemeRewriteJobStatus.IN_FLIGHT)
                    ),
                )
                .limit(1)
            )
            if live is None:
                topic.status = ActiveTopicSnapshotStatus.ACTIVE
    if dismissed:
        db.flush()
        logger.info("dismissed chrome_sponsor_fp theme_jobs=%s", len(dismissed))
    return dismissed
