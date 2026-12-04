"""Best-effort push to Unum when a theme-rewrite job changes state."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_WEBHOOK_PATH = "/api/v1/webhooks/scribely/theme-rewrite"


def _webhook_url() -> str | None:
    explicit = (os.environ.get("THEUNUM_THEME_REWRITE_WEBHOOK_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    base = (os.environ.get("THEUNUM_API_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return None
    path = (os.environ.get("THEUNUM_THEME_REWRITE_WEBHOOK_PATH") or DEFAULT_WEBHOOK_PATH).strip()
    if not path.startswith("/"):
        path = f"/{path}"
    return f"{base}{path}"


def _auth_token() -> str:
    return (
        (os.environ.get("THEUNUM_API_TOKEN") or "").strip()
        or (os.environ.get("THEUNUM_INTEGRATION_TOKEN") or "").strip()
    )


def theme_generation_attempt(job: Any, db: Any | None = None) -> int:
    """1-based count of rewrite jobs for this topic (initial + retries)."""
    topic_id = getattr(job, "active_topic_id", None)
    if topic_id is None:
        return 1
    if db is not None:
        from db.models import ThemeRewriteJob
        from sqlalchemy import func, select

        n = db.scalar(
            select(func.count())
            .select_from(ThemeRewriteJob)
            .where(ThemeRewriteJob.active_topic_id == topic_id)
        )
        return max(1, int(n or 1))
    # Webhook often has no session — fall back if caller set it.
    cached = getattr(job, "generation_attempt", None)
    if isinstance(cached, int) and cached >= 1:
        return cached
    return 1


def theme_rewrite_payload(job: Any, *, db: Any | None = None) -> dict[str, Any]:
    """Serialize ThemeRewriteJob (ORM) for Unum webhook + AdminRealtime."""
    from common.integration_reasons import (
        resolve_theme_job_reason,
        theme_editor_error_message,
    )

    status = getattr(job.status, "value", job.status)
    status_s = str(status)
    draft_id = getattr(job, "draft_id", None)
    active_topic_id = getattr(job, "active_topic_id", None)
    started = getattr(job, "started_at", None)
    finished = getattr(job, "finished_at", None)
    queued = getattr(job, "queued_at", None)
    raw_error = job.error
    failed = status_s == "failed"
    # Always editor-facing copy — never leak grpc:StatusCode dumps to Unum.
    error = theme_editor_error_message(raw_error) if failed and raw_error else raw_error
    preview = getattr(job, "result_preview", None) if failed else None
    attempt = theme_generation_attempt(job, db)
    from common.theme_accept import theme_job_can_accept

    can_accept = theme_job_can_accept(job) if failed else False
    return {
        "job_id": str(job.id),
        "status": status_s,
        "generation_mode": "manual",
        "title": job.title or "",
        "active_topic_id": str(active_topic_id) if active_topic_id else None,
        "draft_id": str(draft_id) if draft_id else None,
        "angle": job.angle,
        "error": error,
        "reason_code": resolve_theme_job_reason(raw_error) if failed else None,
        "can_retry": failed,
        "can_skip": failed,
        "can_accept": can_accept,
        "result_preview": preview if isinstance(preview, dict) else None,
        "has_result_preview": bool(isinstance(preview, dict) and preview),
        "generation_attempt": attempt,
        "llm_model": getattr(job, "llm_model", None),
        "reasoning_effort": getattr(job, "reasoning_effort", None),
        "queued_by": job.queued_by,
        "queued_at": queued.isoformat() if queued is not None else None,
        "started_at": started.isoformat() if started is not None else None,
        "finished_at": finished.isoformat() if finished is not None else None,
        "trace_id": job.trace_id,
    }


def notify_theme_rewrite(job: Any, *, db: Any | None = None, timeout: float = 5.0) -> bool:
    """POST job update to Unum. Never raises — generation must not fail on notify."""
    url = _webhook_url()
    if not url:
        return False
    token = _auth_token()
    if not token:
        logger.warning("theme-rewrite webhook skipped: no THEUNUM_API_TOKEN / INTEGRATION_TOKEN")
        return False

    payload = theme_rewrite_payload(job, db=db)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Theunum-Service-Token": token,
    }
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
        if response.status_code >= 400:
            logger.warning(
                "theme-rewrite webhook HTTP %s job=%s body=%s",
                response.status_code,
                payload.get("job_id"),
                response.text[:300],
            )
            return False
        return True
    except Exception:
        logger.exception(
            "theme-rewrite webhook failed job=%s",
            payload.get("job_id"),
        )
        return False
