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
    """Compact public fields for Queue UI (drop SEO/tags noise).

    Also keeps LLM usage ints when present so accept-from-preview can fill
    ``Draft.llm_*_tokens`` (failed theme jobs never went through draft_apply).
    """
    if not isinstance(data, dict):
        return {}
    out: dict[str, object] = {}
    for key in (
        "title_en",
        "title_ru",
        "body_en",
        "body_ru",
        "suggested_category_slug",
        "rewrite_llm_model",
        "rewrite_llm_key_alias",
    ):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    for key in ("llm_prompt_tokens", "llm_completion_tokens", "llm_total_tokens"):
        raw = data.get(key)
        try:
            n = int(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if n > 0:
            out[key] = n
    return out


def attach_llm_usage_to_preview(
    preview: dict | None,
    *,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    model: str | None = None,
    key_alias: str | None = None,
) -> dict:
    """Merge rewrite usage into a result_preview dict (theme Queue / accept)."""
    out: dict[str, object] = dict(preview or {})
    prompt = max(0, int(prompt_tokens or 0))
    completion = max(0, int(completion_tokens or 0))
    total = max(0, int(total_tokens or 0)) or (prompt + completion)
    if prompt:
        out["llm_prompt_tokens"] = prompt
    if completion:
        out["llm_completion_tokens"] = completion
    if total:
        out["llm_total_tokens"] = total
    if isinstance(model, str) and model.strip():
        out["rewrite_llm_model"] = model.strip()
    if isinstance(key_alias, str) and key_alias.strip():
        out["rewrite_llm_key_alias"] = key_alias.strip()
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
