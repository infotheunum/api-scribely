"""Detect dropped hedges and bare opinion-as-fact (audit F05 / F12 / Hanke)."""

from __future__ import annotations

import re

from rewrite_app.rewrite.modality_check import check_modality_certainty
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


# Opinion piece in source → strong claims in rewrite need nearby attribution.
_OPINION_SOURCE_RE = re.compile(
    r"(?iu)("
    r"economist|экономист|профессор|professor|"
    r"warns?|warned|believes?|argues?|"
    r"предупредил\w*|считает|полагает|по\s+оценк\w*"
    r")"
)
_STRONG_OPINION_CLAIM_RE = re.compile(
    r"(?iu)("
    r"необходимо\s+ежегодн\w*\s+удваива\w*|"
    r"долж\w+\s+удваива\w*\s+выручк\w*|"
    r"неизбежн\w*\s+(?:кризис|обвал|банкротств)|"
    r"банкротств\w+\s+\w+|"
    r"обвал\s+экономик\w*|"
    r"must\s+double\s+(?:revenue|sales)|"
    r"inevitable\s+(?:crisis|collapse)|"
    r"will\s+go\s+bankrupt"
    r")"
)
_ATTR_NEAR_RE = re.compile(
    r"(?iu)("
    r"по\s+мнению|по\s+оценке|по\s+словам|"
    r"считает|предупредил\w*|заявил\w*|отметил\w*|"
    r"according\s+to|said|says|warned|believes|argues"
    r")"
)


def check_opinion_attribution(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Warning when opinion-wire claims appear without speaker attribution."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    if not _OPINION_SOURCE_RE.search(source):
        return []
    findings: list[dict] = []
    for match in _STRONG_OPINION_CLAIM_RE.finditer(rewrite):
        lo = max(0, match.start() - _WINDOW)
        hi = min(len(rewrite), match.end() + _WINDOW)
        if _ATTR_NEAR_RE.search(rewrite[lo:hi]):
            continue
        findings.append(
            finding(
                severity="warning",
                message=(
                    "оценка спикера без атрибуции: "
                    f"«{match.group(0).strip()}» — добавь «по мнению X» / «X считает»"
                ),
                source_span="",
                rewrite_span=match.group(0).strip(),
                category="opinion_bare",
            )
        )
    return findings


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

    findings.extend(
        check_opinion_attribution(source_text=source, rewrite_text=rewrite)
    )
    # Modality / caveat / assumption→fact (NSA/PQC editorial failures).
    findings.extend(
        check_modality_certainty(source_text=source, rewrite_text=rewrite)
    )
    return filter_result(findings)
