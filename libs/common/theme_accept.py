"""Accept failed theme rewrite preview as a manual Draft (editor override)."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from db.enums import (
    DraftRevisionKind,
    DraftStatus,
    GenerationMode,
    ThemeRewriteJobStatus,
    TopicStatus,
)
from db.models import Draft, DraftRevision, NewsCluster, ThemeRewriteJob
from sqlalchemy.orm import Session

from common.integration_reasons import resolve_theme_job_reason
from common.site_categories import resolve_site_category_slug
from common.theme_chrome_fp import is_dismissed_theme_job_error

logger = logging.getLogger(__name__)

_SLUG_SAFE = re.compile(r"[^a-z0-9]+")


def theme_preview_has_body(preview: object | None) -> bool:
    if not isinstance(preview, dict):
        return False
    for key in ("body_ru", "body_en"):
        val = preview.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def theme_job_can_accept(job: Any) -> bool:
    """True when editor may promote result_preview into a Draft.

    ``cluster_id`` is optional: rewrite-service often persists ``result_preview``
    while the worker rollback after gRPC failure leaves ``cluster_id`` null.
    Accept creates a stub cluster when needed.
    """
    status = getattr(getattr(job, "status", None), "value", getattr(job, "status", None))
    if str(status) != ThemeRewriteJobStatus.FAILED:
        return False
    if is_dismissed_theme_job_error(getattr(job, "error", None)):
        return False
    if getattr(job, "draft_id", None) is not None:
        return False
    return theme_preview_has_body(getattr(job, "result_preview", None))


def _ensure_cluster_for_accept(db: Session, job: ThemeRewriteJob, *, trace_id: str) -> uuid.UUID:
    if job.cluster_id is not None:
        return job.cluster_id
    cluster = NewsCluster(
        topic="active_topic",
        topic_status=TopicStatus.IN_TOPIC,
        priority_score=0.0,
        trace_id=trace_id,
    )
    db.add(cluster)
    db.flush()
    job.cluster_id = cluster.id
    if not job.trace_id:
        job.trace_id = trace_id
    logger.info(
        "theme accept stub cluster id=%s job=%s (worker left cluster_id null)",
        cluster.id,
        job.id,
    )
    return cluster.id


def _preview_str(preview: dict, key: str) -> str:
    val = preview.get(key)
    return val.strip() if isinstance(val, str) else ""


def _preview_int(preview: dict, key: str) -> int:
    raw = preview.get(key)
    try:
        return max(0, int(raw))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def llm_usage_from_theme_preview(
    preview: dict, *, fallback_model: str | None = None
) -> tuple[int, int, int, str | None, str | None]:
    """Extract Draft LLM columns from theme result_preview (accept path)."""
    prompt = _preview_int(preview, "llm_prompt_tokens")
    completion = _preview_int(preview, "llm_completion_tokens")
    total = _preview_int(preview, "llm_total_tokens") or (
        prompt + completion if prompt or completion else 0
    )
    model = _preview_str(preview, "rewrite_llm_model") or fallback_model
    key_alias = _preview_str(preview, "rewrite_llm_key_alias") or None
    return prompt, completion, total, model, key_alias


def _slug_from_title(title: str) -> str | None:
    raw = title.strip().lower()
    if not raw:
        return None
    # Keep latin/digits; RU titles fall back to truncated transliteration-free slug.
    ascii_ish = raw.encode("ascii", "ignore").decode("ascii")
    base = _SLUG_SAFE.sub("-", ascii_ish).strip("-")
    if not base:
        base = f"theme-{uuid.uuid4().hex[:10]}"
    return base[:80]


def accept_failed_theme_preview(db: Session, job: ThemeRewriteJob) -> ThemeRewriteJob:
    """Create Draft from job.result_preview and mark job DONE.

    Raises ValueError with stable detail codes for HTTP 409 mapping.
    """
    status = getattr(job.status, "value", job.status)
    if str(status) != ThemeRewriteJobStatus.FAILED:
        raise ValueError("theme_job_not_failed")
    if is_dismissed_theme_job_error(job.error):
        raise ValueError("theme_job_dismissed")
    if job.draft_id is not None:
        raise ValueError("theme_job_already_has_draft")
    preview = job.result_preview if isinstance(job.result_preview, dict) else None
    if not theme_preview_has_body(preview):
        raise ValueError("theme_job_no_preview")
    assert preview is not None

    title_en = _preview_str(preview, "title_en")
    title_ru = _preview_str(preview, "title_ru")
    body_en = _preview_str(preview, "body_en")
    body_ru = _preview_str(preview, "body_ru")
    if not title_en and title_ru:
        title_en = title_ru
    if not title_ru and title_en:
        title_ru = title_en
    if not body_en and body_ru:
        body_en = body_ru
    if not body_ru and body_en:
        body_ru = body_en

    display_title = title_ru or title_en or (job.title or "")
    slug = _slug_from_title(display_title)
    reason = resolve_theme_job_reason(job.error)
    now = datetime.now(UTC)
    trace_id = (job.trace_id or "").strip() or f"theme-accept-{job.id}"
    cluster_id = _ensure_cluster_for_accept(db, job, trace_id=trace_id)

    suggested = _preview_str(preview, "suggested_category_slug")
    hint_text = " ".join(
        part for part in (title_en, body_en, title_ru, body_ru, suggested, job.title or "") if part
    )
    category_slug = resolve_site_category_slug(
        suggested or None,
        db=db,
        hint_text=hint_text,
    )
    from common.reading_time import reading_time_for_draft_bodies

    en_min, ru_min = reading_time_for_draft_bodies(body_en=body_en, body_ru=body_ru)

    prompt_tokens, completion_tokens, total_tokens, preview_model, preview_key = (
        llm_usage_from_theme_preview(preview, fallback_model=job.llm_model)
    )

    draft = Draft(
        cluster_id=cluster_id,
        title_en=title_en,
        body_en=body_en,
        title_ru=title_ru,
        body_ru=body_ru,
        status=DraftStatus.DRAFTING,
        generation_mode=GenerationMode.MANUAL,
        reading_time_min_en=en_min,
        reading_time_min_ru=ru_min,
        generation_meta={
            "theme_job_id": str(job.id),
            "active_topic_id": str(job.active_topic_id) if job.active_topic_id else None,
            "angle": job.angle,
            "llm_model": preview_model or job.llm_model,
            "reasoning_effort": job.reasoning_effort,
            "accepted_from_preview": True,
            "accepted_reason_code": reason,
        },
        trace_id=trace_id,
        rewrite_llm_model=preview_model,
        rewrite_llm_key_alias=preview_key,
        llm_prompt_tokens=prompt_tokens,
        llm_completion_tokens=completion_tokens,
        llm_total_tokens=total_tokens,
        pending_category_slug=category_slug,
        seo_title_en=title_en or None,
        seo_title_ru=title_ru or None,
        slug_en=slug,
        slug_ru=slug,
        og_title_en=title_en or None,
        og_title_ru=title_ru or None,
        content_generated_at=now,
        review_report={
            "accepted_from_preview": True,
            "accepted_reason_code": reason,
        },
    )
    db.add(draft)
    db.flush()
    db.add(
        DraftRevision(
            draft_id=draft.id,
            kind=DraftRevisionKind.AI_GENERATED,
            title_en=title_en,
            body_en=body_en,
            title_ru=title_ru,
            body_ru=body_ru,
        )
    )

    job.draft_id = draft.id
    job.status = ThemeRewriteJobStatus.DONE
    job.finished_at = now
    # Keep result_preview + original error text for audit; status=done hides Queue card.
    db.flush()
    logger.info(
        "theme job accepted_from_preview id=%s draft=%s topic=%s",
        job.id,
        draft.id,
        job.active_topic_id,
    )
    return job
