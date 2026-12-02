"""Deterministic RU copy fixes (audit L02 / L08 leftovers)."""

from __future__ import annotations

import re

# «ИИ моделей» / «ИИ модели» → hyphenated compound.
_AI_MODELS = re.compile(r"(?iu)\bИИ\s+модел(ей|и|ям|ями|ях|ь|ю|я)\b")

# Glued Cyrillic NameName: lowercase letter immediately followed by Capital name.
_GLUED_CYR_NAME = re.compile(r"(?<=[а-яё])([А-ЯЁ][а-яё]{3,})")


def normalize_ru_copy_cleanup(text: str) -> str:
    """Apply light RU spacing/hyphen fixes without changing meaning."""
    if not text:
        return text
    out = _AI_MODELS.sub(lambda m: f"ИИ-модел{m.group(1)}", text)
    out = _GLUED_CYR_NAME.sub(r" \1", out)
    return out
