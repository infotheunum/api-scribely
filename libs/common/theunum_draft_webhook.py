"""Best-effort push to Unum when a Scribely draft is ready for QA."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_WEBHOOK_PATH = "/api/v1/webhooks/scribely/drafts"


def _webhook_url() -> str | None:
    explicit = (os.environ.get("THEUNUM_DRAFT_READY_WEBHOOK_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    base = (os.environ.get("THEUNUM_API_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return None
    path = (os.environ.get("THEUNUM_DRAFT_READY_WEBHOOK_PATH") or DEFAULT_WEBHOOK_PATH).strip()
    if not path.startswith("/"):
        path = f"/{path}"
    return f"{base}{path}"


def _auth_token() -> str:
    return (
        (os.environ.get("THEUNUM_API_TOKEN") or "").strip()
        or (os.environ.get("THEUNUM_INTEGRATION_TOKEN") or "").strip()
    )


def draft_ready_payload(draft: Any) -> dict[str, Any]:
    mode = getattr(draft, "generation_mode", None)
    mode_value = getattr(mode, "value", mode) or "auto"
    meta = dict(getattr(draft, "generation_meta", None) or {})
    title = (
        (getattr(draft, "title_ru", None) or "").strip()
        or (getattr(draft, "title_en", None) or "").strip()
        or ""
    )
    created = getattr(draft, "created_at", None) or getattr(draft, "content_generated_at", None)
    return {
        "draft_id": str(draft.id),
        "generation_mode": str(mode_value),
        "title": title,
        "status": str(getattr(getattr(draft, "status", None), "value", getattr(draft, "status", "")) or ""),
        "theme_job_id": meta.get("theme_job_id"),
        "active_topic_id": meta.get("active_topic_id"),
        "created_at": created.isoformat() if created is not None else None,
        "trace_id": getattr(draft, "trace_id", None),
    }


def notify_draft_ready(draft: Any, *, timeout: float = 5.0) -> bool:
    """POST draft-ready to Unum. Never raises — generation must not fail on notify."""
    url = _webhook_url()
    if not url:
        return False
    token = _auth_token()
    if not token:
        logger.warning("draft-ready webhook skipped: no THEUNUM_API_TOKEN / INTEGRATION_TOKEN")
        return False

    payload = draft_ready_payload(draft)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Theunum-Service-Token": token,
    }
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
        if response.status_code >= 400:
            logger.warning(
                "draft-ready webhook HTTP %s draft=%s body=%s",
                response.status_code,
                payload.get("draft_id"),
                response.text[:300],
            )
            return False
        return True
    except Exception:
        logger.exception(
            "draft-ready webhook failed draft=%s",
            payload.get("draft_id"),
        )
        return False
