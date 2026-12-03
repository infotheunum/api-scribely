"""Certainty / modality fidelity (editorial: recommend≠mandate, caveat retention).

Catches the Dec 2026 NSA/PQC class of failures:
- soft agency language upgraded to obligation/requirement;
- private/unnamed disclosure turned into a named causal fact;
- risk assumptions stated as definitive threat ranking.
"""

from __future__ import annotations

import re

from rewrite_app.rewrite.review_report import finding

# Source soft speech → rewrite hard speech (same story frame).
_SOFT_SOURCE_RE = re.compile(
    r"(?iu)("
    r"рекоменд\w*|"
    r"призвал\w*|"
    r"призвало|"
    r"совету\w*|"
    r"предложил\w*|"
    r"urge[ds]?|"
    r"urging|"
    r"recommend(?:s|ed|ing)?|"
    r"advisory|"
    r"guidance|"
    r"called\s+for|"
    r"call(?:s|ed)?\s+on"
    r")"
)
_HARD_REWRITE_RE = re.compile(
    r"(?iu)("
    r"обязал\w*|"
    r"обязало|"
    r"обязан\w*|"
    r"потребовал\w*|"
    r"требовани\w*|"
    r"с\s+требованием|"
    r"постанов\w*|"
    r"предписал\w*|"
    r"приказал\w*|"
    r"mandate[ds]?|"
    r"requir(?:e|es|ed|ing)|"
    r"ordered|"
    r"must\s+immediately|"
    r"shall\s+immediately"
    r")"
)

# Caveats that must not vanish when the rewrite still talks about the disclosure.
_DISCLOSURE_TOPIC_RE = re.compile(
    r"(?iu)("
    r"раскрыт\w*|"
    r"disclosure|"
    r"открыти\w*|"
    r"discover(?:y|ies)|"
    r"briefed|"
    r"брифинг|"
    r"закрыт\w*\s+раскрыт|"
    r"private(?:ly)?\s+disclos"
    r")"
)
_SOURCE_UNKNOWN_CAVEAT_RE = re.compile(
    r"(?iu)("
    r"не\s+(?:прямо\s+)?(?:не\s+)?указыва\w*|"
    r"не\s+назвал\w*|"
    r"не\s+идентифицир\w*|"
    r"каких\s+именно|"
    r"не\s+раскрыл\w*\s+(?:содержани|компани|детал)|"
    r"no(?:t)?\s+(?:all\s+)?(?:the\s+)?details|"
    r"did\s+not\s+(?:identify|name|disclose)|"
    r"unnamed|"
    r"without\s+naming|"
    r"can'?t\s+give\s+you\s+all\s+the\s+details|"
    r"closed\s+briefing|"
    r"private(?:ly)?\s+disclos"
    r")"
)
_REWRITE_KEEPS_CAVEAT_RE = re.compile(
    r"(?iu)("
    r"не\s+назвал\w*|"
    r"не\s+указал\w*|"
    r"не\s+раскрыл\w*|"
    r"без\s+указания|"
    r"неизвестн\w*|"
    r"не\s+уточн\w*|"
    r"закрыт\w*|"
    r"unnamed|"
    r"did\s+not\s+(?:identify|name|disclose)|"
    r"without\s+naming|"
    r"no(?:t)?\s+(?:all\s+)?details|"
    r"private(?:ly)?\s+disclos"
    r")"
)

# Assumption / risk framing → categorical threat ranking.
_ASSUMPTION_SOURCE_RE = re.compile(
    r"(?iu)("
    r"исходить\s+из\s+риска|"
    r"следует\s+исходить|"
    r"могут\s+быть\s+затронут|"
    r"assume\s+(?:risk|that)|"
    r"should\s+assume|"
    r"risk\s+for\s+everything\s+that\s+uses|"
    r"could\s+be\s+affected"
    r")"
)
_CATEGORICAL_THREAT_RE = re.compile(
    r"(?iu)("
    r"главн\w*\s+угроз\w*\s+представл\w*|"
    r"основн\w*\s+угроз\w*\s+явля\w*|"
    r"the\s+(?:main|primary|biggest)\s+threat\s+is|"
    r"pose[s]?\s+the\s+(?:main|greatest)\s+threat"
    r")"
)

# Public papers glued as the cause of a separate private disclosure story.
_PUBLIC_PAPERS_RE = re.compile(
    r"(?iu)("
    r"anthropic|"
    r"научн\w*\s+работ|"
    r"research\s+papers?|"
    r"lattice|"
    r"решетк"
    r")"
)
_CAUSAL_BRIDGE_RE = re.compile(
    r"(?iu)("
    r"причиной\s+стал|"
    r"в\s+ответ\s+на|"
    r"после\s+открытий|"
    r"из[- ]за\s+открытий|"
    r"triggered\s+by|"
    r"because\s+of\s+(?:the\s+)?(?:discover|research|papers)|"
    r"following\s+(?:the\s+)?(?:anthropic|research)"
    r")"
)


def check_modality_upgrade(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Critical when soft recommend/urge becomes oblige/require."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    if not _SOFT_SOURCE_RE.search(source):
        return []
    hard = _HARD_REWRITE_RE.search(rewrite)
    if not hard:
        return []
    # Soft language still present nearby softens the finding to warning only
    # when rewrite also keeps recommend-class verbs.
    soft_in_rewrite = _SOFT_SOURCE_RE.search(rewrite)
    severity = "warning" if soft_in_rewrite else "critical"
    return [
        finding(
            severity=severity,  # type: ignore[arg-type]
            message=(
                "поднята модальность: в источнике рекомендация/призыв, "
                f"в рерайте «{hard.group(0).strip()}» (рекомендовал ≠ обязал / потребовал)"
            ),
            source_span=_SOFT_SOURCE_RE.search(source).group(0),  # type: ignore[union-attr]
            rewrite_span=hard.group(0).strip(),
            category="modality_upgrade",
        )
    ]


def check_disclosure_caveat(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Critical when unnamed/private disclosure caveat is dropped but topic remains."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    if not _SOURCE_UNKNOWN_CAVEAT_RE.search(source):
        return []
    if not _DISCLOSURE_TOPIC_RE.search(rewrite):
        return []
    if _REWRITE_KEEPS_CAVEAT_RE.search(rewrite):
        return []
    return [
        finding(
            severity="critical",
            message=(
                "снята оговорка о неизвестном/неназванном раскрытии: "
                "если источник не назвал компании или содержание закрытого "
                "брифинга — нельзя выдавать это за установленную причину"
            ),
            source_span=_SOURCE_UNKNOWN_CAVEAT_RE.search(source).group(0),  # type: ignore[union-attr]
            rewrite_span="",
            category="caveat_drop",
        )
    ]


def check_assumption_as_fact(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Critical when «исходить из риска» becomes «главную угрозу представляют»."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    if not _ASSUMPTION_SOURCE_RE.search(source):
        return []
    hit = _CATEGORICAL_THREAT_RE.search(rewrite)
    if not hit:
        return []
    return [
        finding(
            severity="critical",
            message=(
                "предположение выдано за факт: в источнике риск/допущение, "
                f"в рерайте «{hit.group(0).strip()}»"
            ),
            source_span=_ASSUMPTION_SOURCE_RE.search(source).group(0),  # type: ignore[union-attr]
            rewrite_span=hit.group(0).strip(),
            category="assumption_as_fact",
        )
    ]


def check_private_public_conflation(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Warning when rewrite causally ties public papers to a private disclosure."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    # Source must itself separate private disclosure from named public research.
    if not _SOURCE_UNKNOWN_CAVEAT_RE.search(source):
        return []
    if not _PUBLIC_PAPERS_RE.search(rewrite):
        return []
    bridge = _CAUSAL_BRIDGE_RE.search(rewrite)
    if not bridge:
        return []
    # If rewrite still says companies/details unknown, allow papers as parallel track.
    if _REWRITE_KEEPS_CAVEAT_RE.search(rewrite):
        return []
    return [
        finding(
            severity="warning",
            message=(
                "склейка линий: публичные papers / Anthropic поданы как причина "
                f"(«{bridge.group(0).strip()}»), хотя источник отделяет закрытое "
                "раскрытие от открытых исследований"
            ),
            source_span="",
            rewrite_span=bridge.group(0).strip(),
            category="private_public_conflation",
        )
    ]


def check_modality_certainty(*, source_text: str, rewrite_text: str) -> list[dict]:
    """All certainty-fidelity findings for the hedges filter bundle."""
    findings: list[dict] = []
    findings.extend(check_modality_upgrade(source_text=source_text, rewrite_text=rewrite_text))
    findings.extend(check_disclosure_caveat(source_text=source_text, rewrite_text=rewrite_text))
    findings.extend(check_assumption_as_fact(source_text=source_text, rewrite_text=rewrite_text))
    findings.extend(
        check_private_public_conflation(source_text=source_text, rewrite_text=rewrite_text)
    )
    return findings
