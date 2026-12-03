"""Best-effort push to Unum when active-topics snapshot is rebuilt."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_WEBHOOK_PATH = "/api/v1/webhooks/scribely/active-topics"


def _webhook_url() -> str | None:
    explicit = (os.environ.get("THEUNUM_ACTIVE_TOPICS_WEBHOOK_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    base = (os.environ.get("THEUNUM_API_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return None
    path = (
        os.environ.get("THEUNUM_ACTIVE_TOPICS_WEBHOOK_PATH") or DEFAULT_WEBHOOK_PATH
    ).strip()
    if not path.startswith("/"):
        path = f"/{path}"
    return f"{base}{path}"


def _auth_token() -> str:
    return (
        (os.environ.get("THEUNUM_API_TOKEN") or "").strip()
        or (os.environ.get("THEUNUM_INTEGRATION_TOKEN") or "").strip()
    )


def notify_active_topics_rebuilt(
    *,
    built_at: str | None,
    window_hours: int,
    item_count: int,
    mode: str,
    timeout: float = 5.0,
) -> bool:
    """POST rebuild result to Unum. Never raises."""
    url = _webhook_url()
    if not url:
        return False
    token = _auth_token()
    if not token:
        logger.warning("active-topics webhook skipped: no THEUNUM_API_TOKEN / INTEGRATION_TOKEN")
        return False

    payload: dict[str, Any] = {
        "status": "ready",
        "built_at": built_at,
        "window_hours": window_hours,
        "item_count": item_count,
        "mode": mode,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Theunum-Service-Token": token,
    }
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
        if response.status_code >= 400:
            logger.warning(
                "active-topics webhook HTTP %s body=%s",
                response.status_code,
                response.text[:300],
            )
            return False
        return True
    except Exception:
        logger.exception("active-topics webhook failed")
        return False
