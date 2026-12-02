"""Detect dropped hedges next to numeric figures (audit F05 / F12)."""

from __future__ import annotations

import re

from rewrite_app.rewrite.review_report import filter_result, finding

_NUMBER_RE = re.compile(
    r"(?:"
    r"\$\s?\d[\d\s.,]*\d|\d[\d\s.,]*\d\s*(?:%|btc|eth|млн|млрд|тыс|"
    r"million|billion|percent|dollars?|usd)"
    r"|\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?|"
    r"\d+[.,]\d+\s*%"
    r")",
    re.IGNORECASE,
)

# Phrases/stems from Dec 2026 audit — not bare «может».
_HEDGE_RE = re.compile(
    r"(?iu)("
    r"предварительн\w*|"
    r"по\s+оценк\w*|"
    r"по\s+предварительн\w*\s+данн\w*|"
    r"ожидает\w*|"
    r"ожидается|"
    r"может\s+достичь|"
    r"может\s+составить|"
    r"при\s+условии|"
    r"пока\s+не\s+подтвержд\w*|"
    r"не\s+подтвержд\w*|"
    r"soft[\s-]?launch|"
    r"estimated|"
    r"preliminary|"
    r"according\s+to\s+estimates|"
    r"is\s+expected\s+to|"
    r"are\s+expected\s+to|"
    r"may\s+reach|"
    r"subject\s+to"
    r")"
)

_WINDOW = 80


def _normalize_number(token: str) -> str:
    return re.sub(r"[\s\u00a0]", "", token.casefold())


def _hedge_near(text: str, start: int, end: int) -> str | None:
    lo = max(0, start - _WINDOW)
    hi = min(len(text), end + _WINDOW)
    match = _HEDGE_RE.search(text[lo:hi])
    return match.group(0) if match else None


def check_hedges(*, source_text: str, rewrite_text: str) -> dict:
    """Critical when a hedged source number reappears without a hedge."""
    findings: list[dict] = []
    seen: set[str] = set()
    source = source_text or ""
    rewrite = rewrite_text or ""

    for match in _NUMBER_RE.finditer(source):
        hedge = _hedge_near(source, match.start(), match.end())
        if not hedge:
            continue
        norm = _normalize_number(match.group(0))
        if len(norm) < 2:
            continue
        # Find same number in rewrite.
        for rw in _NUMBER_RE.finditer(rewrite):
            if _normalize_number(rw.group(0)) != norm:
                continue
            if _hedge_near(rewrite, rw.start(), rw.end()):
                continue
            key = f"{norm}:{rw.start()}"
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                finding(
                    severity="critical",
                    message=(
                        f"снят hedge «{hedge}» у цифры «{match.group(0).strip()}»"
                    ),
                    source_span=source[max(0, match.start() - 40) : match.end() + 40],
                    rewrite_span=rewrite[max(0, rw.start() - 40) : rw.end() + 40],
                    category="hedge_drop",
                )
            )
            break

    return filter_result(findings)
