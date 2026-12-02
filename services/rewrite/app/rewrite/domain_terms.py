"""Domain-term fidelity: PQ/PAI inversion and crypto jargon simplifications."""

from __future__ import annotations

import re

from rewrite_app.rewrite.review_report import filter_result, finding

_SOURCE_PQ_PAI = re.compile(
    r"(?iu)\b(?:post[\s-]?quantum|post[\s-]?ai|pqai|пост[\s-]?квант\w*)\b"
)

# Inverted sense: "future without AI/quantum" instead of resilience to those threats.
_INVERTED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?iu)будущ\w*\s+без\s+(?:ии|искусственн\w*\s+интеллект\w*)"),
    re.compile(r"(?iu)будущ\w*\s+без\s+квантов\w*"),
    re.compile(
        r"(?iu)без\s+(?:ии|искусственн\w*\s+интеллект\w*)\s+и\s+квантов\w*"
    ),
    re.compile(
        r"(?iu)подготовк\w*\s+\w*\s*к\s+будущ\w*\s+без\s+"
        r"(?:ии|искусственн\w*|квантов\w*)"
    ),
    re.compile(r"(?iu)миру?,?\s+в\s+котором\s+нет\s+(?:ии|квантов\w*)"),
)

_SOURCE_HASH_SIG = re.compile(
    r"(?iu)\b(?:hash[\s-]?based\s+signatures?|хеш[\s-]?подпис\w*)\b"
)
_OVERSAFE_HASH = re.compile(
    r"(?iu)более\s+безопасн\w*.{0,40}хеш\w*|хеш\w*.{0,40}более\s+безопасн\w*"
)
_HAS_SIGNATURE_WORD = re.compile(r"(?iu)подпис")


def check_domain_terms(*, source_text: str, rewrite_text: str) -> dict:
    """Flag inverted PQ/PAI and oversimplified hash-signature wording."""
    source = source_text or ""
    rewrite = rewrite_text or ""
    findings: list[dict] = []

    if _SOURCE_PQ_PAI.search(source):
        for pattern in _INVERTED_PATTERNS:
            match = pattern.search(rewrite)
            if match is None:
                continue
            findings.append(
                finding(
                    severity="critical",
                    message=(
                        "инверсия Post-quantum/Post-AI: «будущее без ИИ/квантовых» "
                        "вместо устойчивости к угрозам ИИ и квантовых вычислений"
                    ),
                    source_span="post-quantum / post-AI",
                    rewrite_span=match.group(0),
                    category="pq_pai_inverted",
                )
            )
            break

    if _SOURCE_HASH_SIG.search(source):
        over = _OVERSAFE_HASH.search(rewrite)
        if over is not None and not _HAS_SIGNATURE_WORD.search(over.group(0)):
            findings.append(
                finding(
                    severity="warning",
                    message=(
                        "hash-based signatures упрощены до «более безопасного хеширования»; "
                        "нужны подписи на основе хеш-функций"
                    ),
                    source_span="hash-based signatures",
                    rewrite_span=over.group(0),
                    category="hash_sig_oversimplified",
                )
            )

    return filter_result(findings)
