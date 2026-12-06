"""Manual theme-rewrite queue (Актуальная тема) — only when dispatch.mode=manual."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import grpc
from common.dispatch_mode import is_manual_dispatch
from common.generation_hours import effective_daily_limit, record_manual_burst_draft
from common.grpc_client import build_rewrite_channel, rewrite_stub
from common.integration_reasons import theme_editor_error_message
from common.llm_token_totals import record_token_usage
from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS
from common.theme_result_preview import (
    preview_from_grpc_trailing_metadata,
)
from common.theunum_draft_webhook import notify_draft_ready
from common.theunum_theme_webhook import notify_theme_rewrite
from common.tracing import get_trace_id, new_trace_id, set_trace_id
from db.app_settings import get_setting
from db.enums import (
    ActiveTopicSnapshotStatus,
    GenerationMode,
    SourceTier,
    SourceType,
    ThemeRewriteJobStatus,
    TopicStatus,
)
from db.models import (
    ActiveTopicSnapshot,
    Draft,
    NewsCluster,
    RawItem,
    Source,
    ThemeRewriteJob,
)
from scribely.rewrite.v1 import rewrite_pb2
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload
from worker_app.dispatch.pipeline import (
    DEFAULT_TARGET_PER_HOUR,
    TARGET_PER_HOUR_SETTING_KEY,
    _persist_draft,
    _usage_from_proto,
)
from worker_app.settings import WorkerSettings

logger = logging.getLogger(__name__)

THEME_TTL_HOURS_KEY = "dispatch.theme_queue_ttl_hours"
DEFAULT_THEME_TTL_HOURS = 24
# Safety net for hung gRPC while this process is alive (> THEME_GRPC_TIMEOUT).
THEME_IN_FLIGHT_TTL_MINUTES_KEY = "dispatch.theme_in_flight_ttl_minutes"
DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES = 15
THEME_BATCH_SIZE = 1
# Bound EnrichCluster / RewriteCluster so a hung rewrite service cannot pin the tick.
THEME_GRPC_TIMEOUT_SEC = 600.0
# Jobs started before this process cannot still be running here (redeploy / crash).
_PROCESS_STARTED_AT = datetime.now(UTC)


def _resolve_theme_article_body(*, url: str, body: str, is_full_text: bool) -> tuple[str, bool]:
    """Prefer stored full text; otherwise fetch the article page before rewrite.

    Raises ValueError with stable codes when the page is withheld/incomplete so
    we do not rewrite a paywall lede.
    """
    from common.fulltext import fetch_article
    from common.source_quality import source_text_has_incomplete_markers

    text = (body or "").strip()
    if is_full_text and len(text) >= THEME_MIN_SOURCE_CHARS:
        if source_text_has_incomplete_markers(text):
            raise ValueError("theme_source_incomplete")
        return text, True
    if url.startswith("http"):
        fetched = fetch_article(url)
        if fetched.withheld:
            raise ValueError("theme_source_withheld")
        if fetched.text:
            fetched_text = fetched.text.strip()
            if len(fetched_text) > len(text):
                text = fetched_text
                is_full_text = True
    if source_text_has_incomplete_markers(text):
        raise ValueError("theme_source_incomplete")
    return text, bool(is_full_text) and len(text) > 500


def _manual_source(db: Session) -> Source:
    source = db.scalar(
        select(Source).where(Source.type == SourceType.MANUAL, Source.deleted_at.is_(None))
    )
    if source is not None:
        return source
    source = Source(
        name="Manual Inject",
        url="https://theunum.io/manual-inject",
        type=SourceType.MANUAL,
        tier=SourceTier.TIER_3,
        language="en",
        is_active=True,
    )
    db.add(source)
    db.flush()
    return source


def _drafts_created_today(db: Session) -> int:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Minsk")
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    return int(
        db.scalar(select(func.count()).select_from(Draft).where(Draft.created_at >= start)) or 0
    )


def _drafts_created_this_hour(db: Session) -> int:
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    return int(
        db.scalar(select(func.count()).select_from(Draft).where(Draft.created_at >= start)) or 0
    )


def cancel_queued_theme_jobs(db: Session) -> int:
    jobs = list(
        db.scalars(
            select(ThemeRewriteJob).where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
        )
    )
    now = datetime.now(UTC)
    for job in jobs:
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.finished_at = now
        job.error = "cancelled: dispatch.mode switched to auto"
    db.flush()
    return len(jobs)


def _requeue_abandoned_theme_job(job: ThemeRewriteJob, *, reason: str) -> None:
    """IN_FLIGHT → QUEUED after crash/redeploy so the tick retries without editor click."""
    job.status = ThemeRewriteJobStatus.QUEUED
    job.started_at = None
    job.finished_at = None
    job.error = reason
    job.cluster_id = None
    job.draft_id = None


def expire_stale_theme_jobs(db: Session) -> tuple[int, list[ThemeRewriteJob]]:
    """Expire old QUEUED + requeue abandoned IN_FLIGHT (redeploy / hung gRPC).

    Returns (changed_count, requeued jobs to webhook after commit).
    """
    ttl = max(1, int(get_setting(db, THEME_TTL_HOURS_KEY, DEFAULT_THEME_TTL_HOURS)))
    cutoff = datetime.now(UTC) - timedelta(hours=ttl)
    now = datetime.now(UTC)
    expired = 0
    for job in db.scalars(
        select(ThemeRewriteJob).where(
            ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED,
            ThemeRewriteJob.queued_at < cutoff,
        )
    ):
        job.status = ThemeRewriteJobStatus.EXPIRED
        job.finished_at = now
        job.error = f"expired after {ttl}h"
        expired += 1

    in_flight_ttl = max(
        5,
        int(
            get_setting(
                db,
                THEME_IN_FLIGHT_TTL_MINUTES_KEY,
                DEFAULT_THEME_IN_FLIGHT_TTL_MINUTES,
            )
        ),
    )
    in_flight_cutoff = now - timedelta(minutes=in_flight_ttl)
    notify: list[ThemeRewriteJob] = []
    for job in db.scalars(
        select(ThemeRewriteJob).where(ThemeRewriteJob.status == ThemeRewriteJobStatus.IN_FLIGHT)
    ):
        started = job.started_at
        # Previous worker process died — reclaim on first tick after boot.
        orphaned_by_restart = started is None or started < _PROCESS_STARTED_AT
        hung_past_ttl = started is not None and started < in_flight_cutoff
        if not orphaned_by_restart and not hung_past_ttl:
            continue
        reason = (
            "requeued_after_worker_restart"
            if orphaned_by_restart
            else f"requeued_stale_in_flight after {in_flight_ttl}m"
        )
        _requeue_abandoned_theme_job(job, reason=reason)
        notify.append(job)
    changed = expired + len(notify)
    if changed:
        db.flush()
        logger.info(
            "theme jobs expire queued=%s requeued_in_flight=%s",
            expired,
            len(notify),
        )
    return changed, notify


def enqueue_theme_rewrite(
    db: Session,
    *,
    active_topic_id: uuid.UUID,
    angle: str | None = None,
    queued_by: str | None = None,
    llm_model: str | None = None,
    reasoning_effort: str | None = None,
) -> ThemeRewriteJob:
    from common.active_topics import claim_active_topic

    topic = db.get(ActiveTopicSnapshot, active_topic_id)
    if topic is None:
        raise ValueError("active_topic_not_found")
    if not topic.member_refs:
        raise ValueError("active_topic_empty")
    # Hide from the pick list immediately; blocks double-gen of the same card.
    claim_active_topic(db, topic)
    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        angle=angle,
        llm_model=llm_model,
        reasoning_effort=reasoning_effort,
        queued_by=queued_by,
        queued_at=datetime.now(UTC),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_theme_rewrite_retry(
    db: Session,
    *,
    active_topic_id: uuid.UUID,
    angle: str | None = None,
    queued_by: str | None = None,
    llm_model: str | None = None,
    reasoning_effort: str | None = None,
) -> ThemeRewriteJob:
    """Re-queue after failed/cancelled/expired — topic stays PICKED (no claim)."""
    from common.active_topics import (
        RETRYABLE_JOB_STATUSES,
        clear_stale_in_flight_theme_jobs,
        get_live_theme_job,
    )

    topic = db.get(ActiveTopicSnapshot, active_topic_id)
    if topic is None:
        raise ValueError("active_topic_not_found")
    if not topic.member_refs:
        raise ValueError("active_topic_empty")
    if topic.status != ActiveTopicSnapshotStatus.PICKED:
        raise ValueError("active_topic_not_picked")

    clear_stale_in_flight_theme_jobs(db, topic.id)
    live = get_live_theme_job(db, topic.id)
    if live is not None:
        # Idempotent Retry: already queued after a previous click.
        if live.status == ThemeRewriteJobStatus.QUEUED:
            return live
        raise ValueError("active_topic_already_queued")

    latest = db.scalar(
        select(ThemeRewriteJob)
        .where(ThemeRewriteJob.active_topic_id == topic.id)
        .order_by(ThemeRewriteJob.queued_at.desc())
        .limit(1)
    )
    if latest is None or latest.status not in RETRYABLE_JOB_STATUSES:
        raise ValueError("active_topic_not_retryable")

    from common.theme_chrome_fp import supersede_older_terminal_theme_jobs

    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        angle=angle if angle is not None else latest.angle,
        llm_model=llm_model if llm_model is not None else latest.llm_model,
        reasoning_effort=(
            reasoning_effort if reasoning_effort is not None else latest.reasoning_effort
        ),
        queued_by=queued_by,
        queued_at=datetime.now(UTC),
    )
    db.add(job)
    db.flush()
    supersede_older_terminal_theme_jobs(db, topic_id=topic.id, keep_job_id=job.id)
    db.flush()
    return job


def _materialize_cluster_for_job(
    db: Session, job: ThemeRewriteJob, topic: ActiveTopicSnapshot
) -> NewsCluster:
    manual = _manual_source(db)
    set_trace_id(new_trace_id())
    trace_id = get_trace_id()
    cluster = NewsCluster(
        id=uuid.uuid4(),
        topic="active_topic",
        topic_status=TopicStatus.IN_TOPIC,
        priority_score=float(topic.score or 0.0),
        trace_id=trace_id,
    )
    db.add(cluster)
    db.flush()

    seen_urls: set[str] = set()
    for ref in topic.member_refs:
        raw_id = ref.get("raw_item_id")
        original = db.get(RawItem, uuid.UUID(str(raw_id))) if raw_id else None
        title = (original.title if original else ref.get("title")) or topic.title
        url = (original.url if original else ref.get("url")) or f"theme://{job.id}/{raw_id}"
        if url in seen_urls:
            continue
        seen_urls.add(url)
        body = (original.body if original else "") or ""
        language = (original.language if original else ref.get("language")) or "en"
        was_full = bool(original.is_full_text) if original else len(body) > 500
        body, is_full = _resolve_theme_article_body(url=url, body=body, is_full_text=was_full)
        # Stable id per job+source so Retry / requeue of the same job does not
        # hit uq_raw_item_source_external_id (UniqueViolation → unexpected_error).
        external_id = f"theme-{job.id}-{raw_id or uuid.uuid4()}"
        existing = db.scalar(
            select(RawItem).where(
                RawItem.source_id == manual.id,
                RawItem.external_id == external_id,
            )
        )
        if existing is not None:
            existing.url = url
            existing.title = title
            existing.body = body
            existing.is_full_text = is_full
            existing.language = language
            existing.trace_id = trace_id
            existing.cluster_id = cluster.id
            existing.is_manual_inject = True
        else:
            db.add(
                RawItem(
                    source_id=manual.id,
                    external_id=external_id,
                    url=url,
                    title=title,
                    body=body,
                    is_full_text=is_full,
                    language=language,
                    is_manual_inject=True,
                    trace_id=trace_id,
                    cluster_id=cluster.id,
                )
            )
    db.flush()
    db.refresh(cluster)
    # Reload with relationships for _build_source_refs pattern.
    cluster = db.scalar(
        select(NewsCluster)
        .where(NewsCluster.id == cluster.id)
        .options(joinedload(NewsCluster.raw_items).joinedload(RawItem.source))
    )
    assert cluster is not None
    total_chars = sum(len((item.body or "").strip()) for item in cluster.raw_items)
    if total_chars < THEME_MIN_SOURCE_CHARS:
        raise ValueError(f"theme_sources_too_thin:{total_chars}<{THEME_MIN_SOURCE_CHARS}")
    logger.info(
        "theme materialize job=%s materials=%s source_chars=%s",
        job.id,
        len(cluster.raw_items),
        total_chars,
    )
    return cluster


def _build_source_refs(cluster: NewsCluster) -> list[rewrite_pb2.SourceRef]:
    from common.source_quality import SOURCE_REF_LIMIT, rank_raw_items

    items = rank_raw_items(list(cluster.raw_items or []), limit=SOURCE_REF_LIMIT)
    return [
        rewrite_pb2.SourceRef(
            raw_item_id=str(item.id),
            title=item.title,
            url=item.url,
            tier=item.source.tier if item.source else SourceTier.TIER_3,
            language=item.language,
            excerpt_or_full_text=item.body or "",
            is_full_text=item.is_full_text,
            source_name=item.source.name if item.source else "",
        )
        for item in items
    ]


def run_theme_rewrite_cycle(db: Session, *, settings: WorkerSettings | None = None) -> dict:
    """Process queued theme jobs when dispatch.mode=manual."""
    if not is_manual_dispatch(db):
        return {"dispatched": 0, "failed": 0, "skipped": "mode_auto"}

    from common.theme_chrome_fp import sweep_theme_queue_noise

    swept = sweep_theme_queue_noise(db, min_source_chars=THEME_MIN_SOURCE_CHARS)
    if any(swept.values()):
        db.commit()

    cleared, stale_notify = expire_stale_theme_jobs(db)
    if cleared:
        db.commit()
        for job in stale_notify:
            notify_theme_rewrite(job, db=db)
    settings = settings or WorkerSettings()
    daily_limit = effective_daily_limit(db)
    remaining_today = max(0, daily_limit - _drafts_created_today(db))
    target_per_hour = max(
        1, int(get_setting(db, TARGET_PER_HOUR_SETTING_KEY, DEFAULT_TARGET_PER_HOUR))
    )
    remaining_this_hour = max(0, target_per_hour - _drafts_created_this_hour(db))
    if remaining_today == 0 or remaining_this_hour == 0:
        return {"dispatched": 0, "failed": 0, "cleared_stale": cleared}

    jobs = list(
        db.scalars(
            select(ThemeRewriteJob)
            .where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
            .order_by(ThemeRewriteJob.queued_at.asc())
            .limit(min(THEME_BATCH_SIZE, remaining_today, remaining_this_hour))
        )
    )
    if not jobs:
        return {"dispatched": 0, "failed": 0, "cleared_stale": cleared}

    channel = build_rewrite_channel(settings)
    stub = rewrite_stub(channel)
    dispatched, failed = 0, 0
    try:
        for job in jobs:
            topic = db.get(ActiveTopicSnapshot, job.active_topic_id)
            if topic is None:
                job.status = ThemeRewriteJobStatus.FAILED
                job.error = "active_topic_missing"
                job.finished_at = datetime.now(UTC)
                failed += 1
                db.commit()
                notify_theme_rewrite(job, db=db)
                continue
            job.status = ThemeRewriteJobStatus.IN_FLIGHT
            job.started_at = datetime.now(UTC)
            db.commit()
            notify_theme_rewrite(job, db=db)
            try:
                cluster = _materialize_cluster_for_job(db, job, topic)
                job.cluster_id = cluster.id
                job.trace_id = cluster.trace_id
                # Commit before enrich/rewrite so a later gRPC abort + rollback
                # does not wipe cluster_id (accept-from-preview needs it).
                db.commit()
                set_trace_id(cluster.trace_id)
                sources = _build_source_refs(cluster)
                enrich_kwargs: dict = {
                    "cluster_id": str(cluster.id),
                    "sources": sources,
                    "trace_id": cluster.trace_id,
                }
                if job.llm_model:
                    enrich_kwargs["llm_model"] = job.llm_model
                if job.reasoning_effort:
                    enrich_kwargs["reasoning_effort"] = job.reasoning_effort
                enrich_resp = stub.EnrichCluster(
                    rewrite_pb2.EnrichClusterRequest(**enrich_kwargs),
                    timeout=THEME_GRPC_TIMEOUT_SEC,
                )
                db.refresh(job)
                if job.status == ThemeRewriteJobStatus.CANCELLED:
                    continue
                # Persist context via existing helper path — import late to avoid cycles.
                from worker_app.dispatch.pipeline import _persist_cluster_context

                _persist_cluster_context(db, cluster.id, enrich_resp.context)
                if enrich_resp.context.political_core or enrich_resp.context.promotional_or_partner:
                    # Keep topic PICKED so Trends never re-offers sponsored /
                    # political-core material after an enrich exclusion.
                    job.status = ThemeRewriteJobStatus.FAILED
                    job.error = enrich_resp.context.exclusion_evidence or "excluded_by_enrich_flags"
                    job.finished_at = datetime.now(UTC)
                    db.commit()
                    notify_theme_rewrite(job, db=db)
                    failed += 1
                    continue
                db.commit()
                rewrite_kwargs: dict = {
                    "context": enrich_resp.context,
                    "trace_id": cluster.trace_id,
                    # Persist rejected title/body onto this job before abort.
                    "theme_job_id": str(job.id),
                }
                if job.llm_model:
                    rewrite_kwargs["llm_model"] = job.llm_model
                if job.reasoning_effort:
                    rewrite_kwargs["reasoning_effort"] = job.reasoning_effort
                rewrite_resp = stub.RewriteCluster(
                    rewrite_pb2.RewriteClusterRequest(**rewrite_kwargs),
                    timeout=THEME_GRPC_TIMEOUT_SEC,
                )
                # Honor API cancel that landed while enrich/rewrite was in flight.
                db.refresh(job)
                if job.status == ThemeRewriteJobStatus.CANCELLED:
                    continue
                draft = _persist_draft(
                    db,
                    cluster,
                    rewrite_resp.draft,
                    prompt_version_id=rewrite_resp.prompt_version_id,
                    trace_id=cluster.trace_id,
                    rewrite_usage=rewrite_resp.rewrite_usage,
                    translate_usage=rewrite_resp.translate_usage,
                    enrich_usage=getattr(enrich_resp, "llm_usage", None),
                )
                draft.generation_mode = GenerationMode.MANUAL
                draft.generation_meta = {
                    "theme_job_id": str(job.id),
                    "active_topic_id": str(topic.id),
                    "angle": job.angle,
                    "llm_model": job.llm_model,
                    "reasoning_effort": job.reasoning_effort,
                    "material_count": topic.material_count,
                    "source_count": topic.source_count,
                }
                job.draft_id = draft.id
                job.status = ThemeRewriteJobStatus.DONE
                job.finished_at = datetime.now(UTC)
                tokens = _usage_from_proto(getattr(enrich_resp, "llm_usage", None)) + (
                    _usage_from_proto(rewrite_resp.rewrite_usage)
                    + _usage_from_proto(rewrite_resp.translate_usage)
                )
                if tokens.total_tokens:
                    record_token_usage(db, tokens, calls=2)
                record_manual_burst_draft(db)
                db.commit()
                notify_theme_rewrite(job, db=db)
                notify_draft_ready(draft)
                dispatched += 1
            except grpc.RpcError as exc:
                job_id = job.id
                db.rollback()
                db.expire_all()
                job = db.get(ThemeRewriteJob, job_id)
                if job is not None and job.status != ThemeRewriteJobStatus.CANCELLED:
                    job.status = ThemeRewriteJobStatus.FAILED
                    # Editor-facing copy for Unum Queue (retry / skip) — not raw gRPC.
                    job.error = theme_editor_error_message(
                        f"grpc:{exc.code()}:{exc.details()}"
                    )[:500]
                    # Prefer preview already committed by rewrite (theme_job_id path);
                    # fall back to gRPC trailing metadata when present.
                    if not job.result_preview:
                        preview = preview_from_grpc_trailing_metadata(
                            getattr(exc, "trailing_metadata", lambda: None)()
                        )
                        if preview:
                            job.result_preview = preview
                    job.finished_at = datetime.now(UTC)
                    db.commit()
                    notify_theme_rewrite(job, db=db)
                    failed += 1
                logger.exception("theme rewrite failed job=%s", job_id)
            except ValueError as exc:
                db.rollback()
                job = db.get(ThemeRewriteJob, job.id)
                if job is not None and job.status != ThemeRewriteJobStatus.CANCELLED:
                    job.status = ThemeRewriteJobStatus.FAILED
                    job.error = theme_editor_error_message(str(exc))[:500]
                    job.finished_at = datetime.now(UTC)
                    db.commit()
                    notify_theme_rewrite(job, db=db)
                    failed += 1
                logger.warning("theme rewrite rejected job=%s err=%s", job.id if job else None, exc)
            except Exception as exc:
                db.rollback()
                job = db.get(ThemeRewriteJob, job.id)
                if job is not None and job.status != ThemeRewriteJobStatus.CANCELLED:
                    job.status = ThemeRewriteJobStatus.FAILED
                    job.error = theme_editor_error_message(
                        f"unexpected_error:{type(exc).__name__}:{exc}"
                    )[:500]
                    job.finished_at = datetime.now(UTC)
                    db.commit()
                    notify_theme_rewrite(job, db=db)
                    failed += 1
                logger.exception("theme rewrite unexpected failure")
    finally:
        channel.close()
    return {"dispatched": dispatched, "failed": failed, "cleared_stale": cleared}
