"""Estimate article reading time in whole minutes (editorial display)."""

from __future__ import annotations

import re

# Same baseline as Unum Knowledge Hub / planned ArticleContentService.
DEFAULT_WORDS_PER_MINUTE = 200
_WORD_RE = re.compile(r"\S+", re.UNICODE)


def count_words(text: str | None) -> int:
    return len(_WORD_RE.findall((text or "").strip()))


def estimate_reading_time_min(
    text: str | None, *, words_per_minute: int = DEFAULT_WORDS_PER_MINUTE
) -> int:
    """Return minutes to read ``text``; empty → 0, otherwise at least 1."""
    words = count_words(text)
    if words <= 0:
        return 0
    wpm = max(1, int(words_per_minute))
    return max(1, (words + wpm - 1) // wpm)


def reading_time_for_draft_bodies(
    *, body_en: str | None, body_ru: str | None
) -> tuple[int, int]:
    """Per-locale minutes for EN/RU bodies (export + Unum Article rows)."""
    return (
        estimate_reading_time_min(body_en),
        estimate_reading_time_min(body_ru),
    )
