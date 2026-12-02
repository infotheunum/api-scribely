"""Advisory filter: monolithic / oversized paragraphs (audit E03)."""

from __future__ import annotations

from common.rewrite_body_format import split_paragraphs
from rewrite_app.rewrite.review_report import filter_result, finding

_LONG_PARA_CHARS = 900
_MONO_CHARS = 900


def check_structure(*, body: str, locale: str = "") -> dict:
    body = (body or "").strip()
    if not body:
        return filter_result([])

    paragraphs = split_paragraphs(body)
    findings: list[dict] = []
    label = f" ({locale})" if locale else ""

    if len(paragraphs) == 1 and len(paragraphs[0]) >= _MONO_CHARS:
        findings.append(
            finding(
                severity="warning",
                message=(
                    f"тело — один длинный абзац{label}: разбей на смысловые блоки "
                    "(и при необходимости добавь ## подзаголовки)"
                ),
                rewrite_span=paragraphs[0][:160],
                category="structure_monolith",
            )
        )

    for para in paragraphs:
        if len(para) >= _LONG_PARA_CHARS and len(paragraphs) > 1:
            findings.append(
                finding(
                    severity="warning",
                    message=(
                        f"абзац слишком длинный{label} ({len(para)} символов): "
                        "один абзац — одна мысль"
                    ),
                    rewrite_span=para[:160],
                    category="structure_long_paragraph",
                )
            )
            break

    return filter_result(findings)


def check_structure_pairs(pairs: list[tuple[str, str]]) -> dict:
    """Merge findings for (locale, body) pairs."""
    findings: list[dict] = []
    for locale, body in pairs:
        part = check_structure(body=body, locale=locale)
        findings.extend(part.get("findings") or [])
    return filter_result(findings)
