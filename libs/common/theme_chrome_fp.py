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
    r"^Sponsored$|"  # bare marker match from sidebar leak
    r"page is labeled:\s*[«\"']?Partner Content|"
    r"TechCrunch page is labeled|"
    r"Al Jazeera\s+(?:помечено|source is marked)|"
    r"помечено как\s*[«\"']Sponsored|"
    r"marked as\s*[«\"']Sponsored|"
    r"is marked\s*[«\"']Sponsored|"
    r"Material is marked as\s*[«\"']Sponsored|"
    r"sponsored/partner source marker\s*[«\"'](?:Sponsored|Partner Content|in partnership with)"
    r")"
)

_THIN_ERROR = re.compile(r"^theme_sources_too_thin:(\d+)<(\d+)\s*$")
_GRPC_UNAVAILABLE = re.compile(r"(?is)^grpc:.*UNAVAILABLE")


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


def _restore_topic_if_idle(db: Session, topic_id) -> None:
    topic = db.get(ActiveTopicSnapshot, topic_id) if topic_id else None
    if topic is None or topic.status != ActiveTopicSnapshotStatus.PICKED:
        return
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
        _restore_topic_if_idle(db, job.active_topic_id)
    if dismissed:
        db.flush()
        logger.info("dismissed chrome_sponsor_fp theme_jobs=%s", len(dismissed))
    return dismissed


def requeue_recoverable_theme_failures(
    db: Session, *, min_source_chars: int, lookback_hours: int = 48
) -> list[ThemeRewriteJob]:
    """Re-queue FAILED jobs that should pass after deploy (thin threshold / gRPC blip)."""
    since = datetime.now(UTC) - timedelta(hours=max(1, lookback_hours))
    rows = list(
        db.scalars(
            select(ThemeRewriteJob).where(
                ThemeRewriteJob.status == ThemeRewriteJobStatus.FAILED,
                ThemeRewriteJob.queued_at >= since,
            )
        )
    )
    requeued: list[ThemeRewriteJob] = []
    for job in rows:
        err = job.error or ""
        thin = _THIN_ERROR.match(err.strip())
        recover = False
        if thin and int(thin.group(1)) >= min_source_chars:
            recover = True
        elif _GRPC_UNAVAILABLE.search(err):
            recover = True
        if not recover:
            continue
        job.status = ThemeRewriteJobStatus.QUEUED
        job.error = None
        job.started_at = None
        job.finished_at = None
        requeued.append(job)
    if requeued:
        db.flush()
        logger.info("requeued recoverable theme_jobs=%s", len(requeued))
    return requeued
