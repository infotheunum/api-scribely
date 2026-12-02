"""Normalize Western money formatting for RU public copy (audit L07)."""

from __future__ import annotations

import re

# $1,600 / €8,379.67 / £12,000.5 — currency optional.
_WESTERN_MONEY = re.compile(
    r"(?<![\w.])([$€₽£])?\s*(\d{1,3}(?:,\d{3})+)(?:\.(\d{1,2}))?(?![\d,])"
)

_FULL_MILLION = re.compile(r"(?iu)\bмиллионов\b")
_FULL_BILLION = re.compile(r"(?iu)\bмиллиардов\b")


def _group_int(digits: str) -> str:
    # digits already without commas
    parts: list[str] = []
    while digits:
        parts.append(digits[-3:])
        digits = digits[:-3]
    return " ".join(reversed(parts))


def _replace_money(match: re.Match[str]) -> str:
    currency = match.group(1) or ""
    int_part = match.group(2).replace(",", "")
    frac = match.group(3)
    grouped = _group_int(int_part)
    if frac is not None:
        return f"{currency}{grouped},{frac}"
    return f"{currency}{grouped}"


def normalize_ru_money_typography(text: str) -> str:
    """Apply house RU money rules without changing numeric magnitude."""
    if not text:
        return text
    out = _WESTERN_MONEY.sub(_replace_money, text)
    out = _FULL_MILLION.sub("млн", out)
    out = _FULL_BILLION.sub("млрд", out)
    return out
