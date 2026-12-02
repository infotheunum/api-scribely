"""Financial / crypto metric glossary: confusion pairs for rewrite filter."""

from __future__ import annotations

import re
import uuid
from typing import Any

from db.app_settings import get_setting, set_setting
from rewrite_app.rewrite.quote_check import quote_spans
from rewrite_app.rewrite.review_report import filter_result, finding
from sqlalchemy.orm import Session

GLOSSARY_KEY = "rewrite.financial_glossary"
GLOSSARY_DESCRIPTION = (
    "Confusion pairs for rewrite glossary filter: JSON array of "
    "{label, source_markers, confused_as}. Fires when source has a marker "
    "and rewrite uses a confused term without keeping any marker."
)

# Audit Dec 2026: OI≠оборот, AUM≠custody, position notional≠loss, etc.
DEFAULT_GLOSSARY: list[dict[str, Any]] = [
    {
        "label": "custody ≠ AUM",
        "source_markers": [
            "assets under custody",
            "under custody",
            "под кастоди",
            "кастодиальн",
            "assets in custody",
        ],
        "confused_as": [
            "assets under management",
            " under management",
            "aum",
            "под управлением",
            "активы под управлением",
        ],
    },
    {
        "label": "open interest ≠ оборот",
        "source_markers": [
            "open interest",
            "открытый интерес",
            "открытого интереса",
        ],
        "confused_as": [
            "trading volume",
            "объём торгов",
            "объем торгов",
            "оборот торгов",
            "торговый оборот",
        ],
    },
    {
        "label": "position notional ≠ realized loss",
        "source_markers": [
            "notional value",
            "notional size",
            "position size of",
            "размер позиции",
            "номинал позиции",
            "номинальная стоимость позиции",
        ],
        "confused_as": [
            "realized loss",
            "realized pnl",
            "убыток составил",
            "зафиксировал убыток",
            "зафиксировала убыток",
            "списал убыток",
            "списала убыток",
        ],
    },
    {
        "label": "blocked transactions ≠ attacks",
        "source_markers": [
            "blocked transaction",
            "blocked transactions",
            "заблокированн",
        ],
        "confused_as": [
            "number of attacks",
            "число атак",
            "количество атак",
            "атак было",
        ],
    },
    {
        # Editorial Dec 2026 (Hanke/Anthropic): revenue must stay «выручка».
        "label": "revenue ≠ доходы",
        "source_markers": [
            "revenue",
            "revenues",
            "выручка",
            "выручки",
            "выручку",
        ],
        "confused_as": [
            "доходы",
            "доходов",
            "доходам",
            "income",
            "earnings",
        ],
    },
    {
        # Contractual compute/lease commitments are not balance-sheet debt.
        "label": "commitments ≠ долг",
        "source_markers": [
            "contractual commitment",
            "contractual commitments",
            "contractual obligation",
            "contractual obligations",
            "purchase commitment",
            "контрактные обязательства",
            "договорные обязательства",
            "обязательства по контракт",
        ],
        "confused_as": [
            "долг компании",
            "задолженность компании",
            "кредитная задолженность",
            "долговая нагрузка компании",
            "company debt",
            "its debt",
        ],
    },
]


def parse_glossary(raw: Any) -> list[dict[str, Any]]:
    if raw is None or raw == "":
        return [dict(item) for item in DEFAULT_GLOSSARY]
    if not isinstance(raw, list):
        return [dict(item) for item in DEFAULT_GLOSSARY]
    parsed: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip() or "glossary"
        markers = [
            str(m).strip()
            for m in (item.get("source_markers") or [])
            if str(m).strip()
        ]
        confused = [
            str(m).strip() for m in (item.get("confused_as") or []) if str(m).strip()
        ]
        if not markers or not confused:
            continue
        parsed.append(
            {"label": label, "source_markers": markers, "confused_as": confused}
        )
    return parsed or [dict(item) for item in DEFAULT_GLOSSARY]


def merge_glossary(db_rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Code defaults ∪ DB rows; DB wins on same label."""
    merged: dict[str, dict[str, Any]] = {
        str(item["label"]).casefold(): dict(item) for item in DEFAULT_GLOSSARY
    }
    for item in db_rows or []:
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        markers = [
            str(m).strip()
            for m in (item.get("source_markers") or [])
            if str(m).strip()
        ]
        confused = [
            str(m).strip() for m in (item.get("confused_as") or []) if str(m).strip()
        ]
        if not markers or not confused:
            continue
        merged[label.casefold()] = {
            "label": label,
            "source_markers": markers,
            "confused_as": confused,
        }
    return list(merged.values())


def get_glossary(db: Session | None) -> list[dict[str, Any]]:
    if db is None:
        return [dict(item) for item in DEFAULT_GLOSSARY]
    raw = get_setting(db, GLOSSARY_KEY, None)
    if raw is None or raw == "":
        return [dict(item) for item in DEFAULT_GLOSSARY]
    return merge_glossary(parse_glossary(raw))


def set_glossary(
    db: Session,
    rows: list[dict[str, Any]],
    *,
    updated_by: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    normalized = parse_glossary(rows)
    set_setting(
        db,
        GLOSSARY_KEY,
        normalized,
        description=GLOSSARY_DESCRIPTION,
        updated_by=updated_by,
    )
    return normalized


def _contains_any(text: str, needles: list[str]) -> str | None:
    lowered = (text or "").casefold()
    for needle in needles:
        if needle.casefold() in lowered:
            return needle
    return None


def _outside_quotes(text: str, start: int) -> bool:
    spans = quote_spans(text)
    return not any(a <= start < b for a, b in spans)


def find_glossary_confusions(
    *,
    source_text: str,
    rewrite_text: str,
    glossary: list[dict[str, Any]] | None = None,
) -> dict:
    catalog = glossary if glossary is not None else DEFAULT_GLOSSARY
    findings: list[dict] = []
    seen: set[str] = set()
    for item in catalog:
        label = str(item.get("label") or "glossary")
        markers = list(item.get("source_markers") or [])
        confused = list(item.get("confused_as") or [])
        if not _contains_any(source_text, markers):
            continue
        # Rewrite still keeps a source marker → not a rebound.
        if _contains_any(rewrite_text, markers):
            continue
        for term in confused:
            pattern = re.compile(re.escape(term), re.IGNORECASE)
            for match in pattern.finditer(rewrite_text or ""):
                if not _outside_quotes(rewrite_text, match.start()):
                    continue
                key = f"{label}:{match.group(0).casefold()}:{match.start()}"
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    finding(
                        severity="critical",
                        message=f"путаница метрики ({label}): «{match.group(0)}»",
                        source_span=_contains_any(source_text, markers) or "",
                        rewrite_span=match.group(0),
                        category="glossary",
                    )
                )
    return filter_result(findings)


def glossary_prompt_block(glossary: list[dict[str, Any]] | None = None) -> str:
    """Compact system-prompt appendix from active glossary pairs."""
    catalog = glossary if glossary is not None else DEFAULT_GLOSSARY
    lines = [
        "ГЛОССАРИЙ МЕТРИК (не подменяй смысл показателя):",
    ]
    for item in catalog:
        label = item.get("label") or "pair"
        markers = ", ".join(item.get("source_markers") or [])
        confused = ", ".join(item.get("confused_as") or [])
        lines.append(f"- {label}: источник «{markers}» ≠ рерайт «{confused}».")
    return "\n".join(lines)
