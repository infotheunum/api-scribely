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
DISMISS_SPONSORED_REASON = "dismissed: sponsored_or_partner"
DISMISS_THIN_REASON = "dismissed: theme_too_thin"
DISMISS_EDITOR_SKIP = "dismissed: editor_skip"
SUPERSEDED_BY_RETRY = "superseded_by_retry"

# LLM / probe wording from *site chrome* only (AJ/TC nav). Real article
# «Sponsored» badges must stay FAILED so Trends does not re-offer them.
_CHROME_FP_ERROR = re.compile(
    r"(?is)(?:"
    r"page is labeled:\s*[«\"']?Partner Content|"
    r"TechCrunch page is labeled|"
    r"Al Jazeera\s+(?:помечено|source is marked)|"
    r"Al Jazeera\s+помечено как\s*[«\"']Sponsored|"
    r"sponsored/partner source marker\s*[«\"'](?:Partner Content|in partnership with)"
    r")"
)

# Real enrich / compliance exclusions — hide from Queue, keep topic PICKED.
_SPONSORED_EXCLUSION = re.compile(
    r"(?is)(?:"
    r"\bsponsored\b|"
    r"promotional_or_partner|"
    r"COMPLIANCE:\s*sponsored_or_partner|"
    r"partner(?:'s)?\s+content|"
    r"excluded_by_enrich_flags|"
    r"спонсорск|"
    r"рекламн\w*\s+материал"
    r")"
)

_THIN_ERROR = re.compile(r"^theme_sources_too_thin:(\d+)<(\d+)\s*$")
_GRPC_UNAVAILABLE = re.compile(r"(?is)^grpc:.*UNAVAILABLE")
_INTEGRITY_RETRY = re.compile(
    r"(?is)(?:UniqueViolation|IntegrityError|uq_raw_item_source_external_id)"
)


def is_chrome_sponsor_false_positive_error(error: str | None) -> bool:
    if not error:
        return False
    return _CHROME_FP_ERROR.search(error) is not None


def is_sponsored_exclusion_error(error: str | None) -> bool:
    """True for real sponsored/partner exclusions (not AJ/TC chrome FP)."""
    if not error or is_chrome_sponsor_false_positive_error(error):
        return False
    return _SPONSORED_EXCLUSION.search(error) is not None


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


def dismiss_sponsored_theme_failures(
    db: Session, *, lookback_hours: int = 48
) -> list[ThemeRewriteJob]:
    """Hide real sponsored exclusions from Queue; keep topics PICKED (not Trends)."""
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
        if not is_sponsored_exclusion_error(job.error):
            continue
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.error = DISMISS_SPONSORED_REASON
        job.finished_at = datetime.now(UTC)
        dismissed.append(job)
        # Intentionally do NOT restore — sponsored must not reappear in Trends.
    if dismissed:
        db.flush()
        logger.info("dismissed sponsored theme_jobs=%s", len(dismissed))
    return dismissed


def dismiss_irreversible_thin_theme_failures(
    db: Session, *, min_source_chars: int, lookback_hours: int = 48
) -> list[ThemeRewriteJob]:
    """Hide thin failures that cannot pass the current min without new sources."""
    since = datetime.now(UTC) - timedelta(hours=max(1, lookback_hours))
    floor = max(1, int(min_source_chars))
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
        thin = _THIN_ERROR.match((job.error or "").strip())
        if not thin or int(thin.group(1)) >= floor:
            continue
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.error = DISMISS_THIN_REASON
        job.finished_at = datetime.now(UTC)
        dismissed.append(job)
        # Keep PICKED — nothing useful to regenerate without more source text.
    if dismissed:
        db.flush()
        logger.info("dismissed thin theme_jobs=%s floor=%s", len(dismissed), floor)
    return dismissed


def skip_failed_theme_job(db: Session, job: ThemeRewriteJob) -> ThemeRewriteJob:
    """Editor removes a failed Queue card — hide job, keep topic PICKED."""
    if job.status != ThemeRewriteJobStatus.FAILED:
        raise ValueError("theme_job_not_failed")
    if is_dismissed_theme_job_error(job.error):
        return job
    job.error = DISMISS_EDITOR_SKIP
    job.finished_at = job.finished_at or datetime.now(UTC)
    db.flush()
    logger.info("theme job editor_skip id=%s topic=%s", job.id, job.active_topic_id)
    return job


def sweep_theme_queue_noise(
    db: Session, *, min_source_chars: int, lookback_hours: int = 48
) -> dict[str, int]:
    """Chrome-FP restore + hide sponsored/thin + requeue recoverable failures."""
    chrome = dismiss_chrome_sponsor_false_positive_jobs(db, lookback_hours=lookback_hours)
    sponsored = dismiss_sponsored_theme_failures(db, lookback_hours=lookback_hours)
    thin = dismiss_irreversible_thin_theme_failures(
        db, min_source_chars=min_source_chars, lookback_hours=lookback_hours
    )
    requeued = requeue_recoverable_theme_failures(
        db, min_source_chars=min_source_chars, lookback_hours=lookback_hours
    )
    return {
        "chrome_fp": len(chrome),
        "sponsored": len(sponsored),
        "thin": len(thin),
        "requeued": len(requeued),
    }


def requeue_recoverable_theme_failures(
    db: Session, *, min_source_chars: int, lookback_hours: int = 48
) -> list[ThemeRewriteJob]:
    """Re-queue FAILED jobs that should pass after deploy (thin≥min / gRPC / UniqueViolation)."""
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
        elif _INTEGRITY_RETRY.search(err):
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
