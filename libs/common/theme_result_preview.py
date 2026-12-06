"""Rejected rewrite title/body preview for theme Queue (gRPC → job.result_preview)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

# Must match rewrite servicer trailing metadata key (-bin = raw UTF-8 bytes).
RESULT_PREVIEW_METADATA_KEY = "x-scribely-result-preview-bin"


def preview_from_rewrite_payload(data: dict) -> dict:
    """Compact public fields for Queue UI (drop SEO/tags noise)."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for key in (
        "title_en",
        "title_ru",
        "body_en",
        "body_ru",
        "suggested_category_slug",
    ):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    return out


def preview_from_grpc_trailing_metadata(metadata: Iterable[Any] | None) -> dict | None:
    """Parse rejected rewrite preview from gRPC trailing metadata."""
    if not metadata:
        return None
    try:
        items = dict(metadata)
    except Exception:
        return None
    raw = items.get(RESULT_PREVIEW_METADATA_KEY)
    if raw is None:
        return None
    try:
        if isinstance(raw, bytes):
            text = raw.decode("utf-8")
        else:
            text = str(raw)
        data = json.loads(text)
    except Exception as exc:
        logger.warning("theme result_preview metadata parse failed: %s", exc)
        return None
    preview = preview_from_rewrite_payload(data if isinstance(data, dict) else {})
    return preview or None
