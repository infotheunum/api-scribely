"""Source-body quality gates shared by ingest, Trends, and rewrite dispatch."""

from __future__ import annotations

from typing import Any, Protocol

from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS

# How many cluster/theme members we send into Enrich/Rewrite.
SOURCE_REF_LIMIT = 3

_INCOMPLETE_SOURCE_MARKERS = (
    "read the full story",
    "read more",
    "continue reading",
    "subscribe to continue",
    "subscribers only",
    "paywall",
    "login to continue",
    "sign in to continue",
    "for subscribers",
    "читать далее",
    "читайте полностью",
    "полный текст",
    "для продолжения",
    "оформите подписку",
)


class _BodyItem(Protocol):
    body: str | None
    is_full_text: bool


def source_config_bool(config: dict | None, key: str, default: bool = False) -> bool:
    if not isinstance(config, dict):
        return default
    raw = config.get(key, default)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return default


def source_min_body_chars(config: dict | None) -> int:
    """Per-source floor; default theme/editorial minimum (1000)."""
    floor = THEME_MIN_SOURCE_CHARS
    if not isinstance(config, dict):
        return floor
    raw = config.get("min_body_chars")
    if raw is None:
        return floor
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return floor


def should_fetch_article(
    *,
    summary: str | None,
    looks_summary_only: bool,
    config: dict | None,
) -> bool:
    """Whether ingest should HTTP-fetch the article page."""
    if source_config_bool(config, "always_fetch"):
        return True
    if source_config_bool(config, "skip_rss_body"):
        return True
    text = (summary or "").strip()
    if looks_summary_only:
        return True
    return len(text) < source_min_body_chars(config)


def source_text_has_incomplete_markers(sources_text: str) -> bool:
    """Paywall / continue-reading cues (independent of length)."""
    lowered = (sources_text or "").strip().lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _INCOMPLETE_SOURCE_MARKERS)


def source_text_looks_incomplete(
    sources_text: str, *, include_sparse: bool = True
) -> bool:
    """RSS excerpt / paywall stubs must not be treated as full articles.

    ``include_sparse=True`` (rewrite prompt floor): short bodies use the sparse
    band. Dispatch quarantine should pass ``include_sparse=False`` and only
    block marker / empty paywall ledes — thin bodies use the thin gate.
    """
    text = (sources_text or "").strip()
    if not text:
        return True
    if include_sparse:
        from common.rewrite_body_limits import is_sparse_source

        if is_sparse_source(len(text)):
            return True
    return source_text_has_incomplete_markers(text)


def raw_item_rank_key(item: Any) -> tuple:
    """Higher is better: full text, longer body, better (lower) tier number."""
    body_len = len((getattr(item, "body", None) or "").strip())
    is_full = 1 if bool(getattr(item, "is_full_text", False)) else 0
    source = getattr(item, "source", None)
    tier_val = getattr(source, "tier", None) if source is not None else None
    # Enum or int; unknown → worst.
    try:
        tier_num = int(getattr(tier_val, "value", tier_val) or 99)
    except (TypeError, ValueError):
        tier_num = 99
    return (is_full, body_len, -tier_num)


def rank_raw_items(items: list, *, limit: int = SOURCE_REF_LIMIT) -> list:
    """Return up to ``limit`` best raw items for rewrite."""
    ordered = sorted(items, key=raw_item_rank_key, reverse=True)
    cap = max(1, int(limit))
    return ordered[:cap]
