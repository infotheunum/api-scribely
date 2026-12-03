"""Deterministic filters 1–3: missing / invented / distorted facts.

Architecture (do not turn this into a growing word dump):

- **Code owns algorithms**: number/date parsers, magnitude equivalence
  (``$13B`` ↔ ``$13 млрд``, ``60 ألف`` ↔ ``60 000``), fuzzy name fold.
- **Missing names = enrichment ``[who]`` only**, never Title-Case body noise
  (``Music Business``, ``Higher Fed``). Collective roles (``Economists``)
  are a closed linguistic class, not a per-draft allow-list.
- **Do not critical-check what we cannot verify** (Arabic/CJK → RU translit).
- **Ban/style phrase lists** live in ``banned_phrases.py`` / AppSetting —
  not here. If a check needs endless new stop-words, the check is wrong:
  generalize the matcher or drop the rule.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from rapidfuzz import fuzz
from rewrite_app.rewrite.review_report import filter_result, finding

# Fuzzy name match (same-script + RU↔EN after fold). Editorial translit noise.
_NAME_FUZZY_FULL = 84
_NAME_FUZZY_TOKEN = 80
_NAME_FUZZY_SHORT = 72  # Wood↔Vud, Su↔Su
# Fluff rewrite: too few source anchors survive → critical even if some are warnings.
_COVERAGE_FLOOR_PCT = 35
# With who-only name anchors, two money/name hits already detect fluff.
_COVERAGE_MIN_ANCHORS = 2

_CURRENCY = r"(?:\$|€|£|¥|USD|EUR|RUB|USDT)"
# Spaced units (млн/billion/ألف) or attached finance shorthand ($13B, 60k, 450M).
_SUFFIX = (
    r"(?:"
    r"\s*(?:млн|млрд|тыс\.?|ألف|مليون|مليار|"
    r"миллион(?:а|ов)?|миллиард(?:а|ов)?|"
    r"million|billion|thousand|btc|eth|%|pct|процент(?:а|ов)?)"
    r"|(?:[KMBkmb]|bn)\b"
    r")"
)
_NUMBER_RE = re.compile(
    rf"(?i)(?<![A-Za-zА-Яа-я0-9])"
    rf"(?:{_CURRENCY}\s*)?"
    rf"(?:\d{{1,3}}(?:[\s,]\d{{3}})+|\d+)"
    rf"(?:[.,]\d+)?"
    rf"{_SUFFIX}?"
)

# Tweet/article/tx IDs and similar — not editorial facts.
_MAX_PLAIN_DIGITS = 7
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
_HEX_ID_RE = re.compile(r"\b0x[a-fA-F0-9]{8,}\b")

_MONTHS = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "ма": 5,  # май/мая
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# EN month abbreviations must be whole words: otherwise «mar» matches market,
# «dec» matches decided → false «пропала дата».
_MONTH_ABBR = (
    r"jan\.?|feb\.?|mar\.?|apr\.?|jun\.?|jul\.?|aug\.?|sep(?:t)?\.?|oct\.?|nov\.?|dec\.?"
)
_MONTH_NAME_EN = (
    r"january|february|march|april|may|june|july|august|september|october|"
    r"november|december"
)
_DATE_RE = re.compile(
    r"(?i)(?:\b(?:в|во)\s+)?"
    r"(?:"
    r"(?P<day>\d{1,2})\s+"
    r"(?P<month_name>января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря|"
    + _MONTH_NAME_EN
    + r"|(?:"
    + _MONTH_ABBR
    + r")\b)"
    r"(?:\s+(?P<year1>20\d{2}))?"
    r"|"
    r"(?P<month_only>январе|феврале|марте|апреле|мае|июне|июле|августе|"
    r"сентябре|октябре|ноябре|декабре|"
    + _MONTH_NAME_EN
    + r"|(?:"
    + _MONTH_ABBR
    + r")\b)"
    r"(?:\s+(?P<year2>20\d{2}))?"
    r"|"
    r"\b(?P<month_abbr>jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?"
    r"\s+(?P<day2>\d{1,2})"
    r"(?:,?\s+(?P<year3>20\d{2}))?"
    r"|"
    r"(?P<iso>20\d{2}-\d{2}-\d{2})"
    r")"
)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")

# Stable EN↔RU place/org aliases (fixed set — not a growing FP dump).
_PLACE_ALIASES: tuple[tuple[str, str], ...] = (
    ("middle east", "ближний восток"),
    ("central america", "центральной америки"),
    ("central america", "центральная америка"),
    ("united states", "соединённые штаты"),
    ("united states", "соединенные штаты"),
    ("wall street journal", "уолл-стрит джорнал"),
    ("european central bank", "европейский центральный банк"),
    ("national security agency", "национальное агентство безопасности"),
    ("cybersecurity and infrastructure security agency", "агентство по кибербезопасности"),
)

# Known agency/org acronyms: EN form → acceptable rewrite surface forms (RU+EN).
_ORG_ACRONYM_ALIASES: dict[str, frozenset[str]] = {
    "nsa": frozenset({"nsa", "анб", "anb"}),
    "cisa": frozenset({"cisa", "сиса"}),
    "nist": frozenset({"nist", "нист"}),
    "fbi": frozenset({"fbi", "фбр"}),
    "sec": frozenset({"sec", "сек"}),
    "fed": frozenset({"fed", "фрс"}),
    "ecb": frozenset({"ecb", "ецб"}),
    "imf": frozenset({"imf", "мвф"}),
    "nato": frozenset({"nato", "нато"}),
    "oncd": frozenset({"oncd"}),
}

_WHO_FACT_RE = re.compile(r"^-\s*\[who\]\s*(.+)$", re.I | re.M)
_WHEN_FACT_RE = re.compile(r"^-\s*\[when\]\s*(.+)$", re.I | re.M)
_NUMBER_FACT_RE = re.compile(r"^-\s*\[number\]\s*(.+)$", re.I | re.M)

# Collective roles are never required person anchors (closed linguistic class).
_GENERIC_ROLES = frozenset(
    {
        "economist",
        "economists",
        "analyst",
        "analysts",
        "expert",
        "experts",
        "official",
        "officials",
        "researcher",
        "researchers",
        "source",
        "sources",
        "observer",
        "observers",
        "authorities",
        "regulators",
        "traders",
        "investors",
        "экономист",
        "экономисты",
        "аналитик",
        "аналитики",
        "эксперт",
        "эксперты",
        "источник",
        "источники",
        "регулятор",
        "регуляторы",
    }
)

# Narrow direction inversions (same sentence / short window).
_DIRECTION_PAIRS: tuple[tuple[str, str], ...] = (
    ("overbought", "oversold"),
    ("перекуплен", "перепродан"),
    ("перекупленность", "перепроданность"),
    ("long position", "short position"),
    ("длинн", "коротк"),  # длинные/короткие позиции
)

_NAME_EN_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b")
_NAME_RU_RE = re.compile(r"\b([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+)+)\b")

# Outlet / geography strings that Title-Case extractors misread as people.
_STOP_NAMES = frozenset(
    {
        "The Block",
        "Coin Telegraph",
        "Cointelegraph",
        "United States",
        "New York",
        "Wall Street",
        "White House",
        "Federal Reserve",
        "European Union",
        "Token Sale",
        "Spins Out",
        "Onchain Finance",
        "Why Did",
        "Months After",
        "Chief Commercial",
    }
)

# Headline/title-case noise tokens.
_NAME_STOP_TOKENS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "to",
        "from",
        "with",
        "by",
        "at",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "why",
        "how",
        "what",
        "when",
        "where",
        "who",
        "which",
        "this",
        "that",
        "these",
        "those",
        "after",
        "before",
        "new",
        "old",
        "more",
        "most",
        "over",
        "under",
        "into",
        "about",
        "did",
        "does",
        "do",
        "sale",
        "spins",
        "out",
        "months",
        "token",
        "tokens",
        "finance",
        "market",
        "markets",
        "crypto",
        "bitcoin",
        "update",
        "report",
        "news",
        "pattern",
        "patterns",
        "accumulation",
        "distribution",
        "support",
        "resistance",
        "breakout",
        "rally",
        "crash",
        "price",
        "prices",
        "volume",
        "trend",
        "bull",
        "bear",
        "capital",
        "капитала",
        "капитал",
        "higher",
        "lower",
        "rising",
        "falling",
    }
)


@dataclass(frozen=True)
class _NumberHit:
    raw: str
    value: float
    kind: str  # money|crypto|percent|plain


@dataclass(frozen=True)
class _DateHit:
    raw: str
    month: int | None
    day: int | None
    year: int | None
    key: str


def _strip_noise(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _scrub_non_fact_noise(text: str) -> str:
    """Drop URLs / hex ids so tweet/article IDs are not treated as facts."""
    cleaned = _URL_RE.sub(" ", text or "")
    cleaned = _HEX_ID_RE.sub(" ", cleaned)
    return cleaned


def _digit_run_len(token: str) -> int:
    digits = re.sub(r"\D", "", token)
    return len(digits)


def _parse_number(raw: str) -> _NumberHit | None:
    token = raw.strip()
    if not token:
        return None
    lower = token.lower()
    kind = "plain"
    if re.search(
        r"[\$€£¥]|usd|eur|rub|usdt|млн|млрд|миллион|миллиард|million|billion|"
        r"ألف|مليون|مليار",
        lower,
    ):
        kind = "money"
    if re.search(r"\bbtc\b|\beth\b", lower):
        kind = "crypto"
    if "%" in token or "pct" in lower or "процент" in lower:
        kind = "percent"
    # Attached $60k / 80k / $13B without currency still counts as money shorthand.
    if kind == "plain" and re.search(r"(?i)\d\s*[kmb]\b", lower):
        kind = "money"

    # Bare long integers (tweet/article IDs) are not financial facts.
    if kind == "plain" and _digit_run_len(token) > _MAX_PLAIN_DIGITS:
        return None

    multiplier = 1.0
    # Match "60k"/"$13B" (attached), "60 thousand", and Arabic ألف/مليون/مليار.
    if re.search(r"млрд|миллиард|billion|مليار|(?<![a-z])bn\b|(?<=\d)b\b", lower):
        multiplier = 1_000_000_000
    elif re.search(r"млн|миллион|million|مليون|(?<![a-z])m\b|(?<=\d)m\b", lower) and not re.search(
        r"\bbtc\b|\beth\b", lower
    ):
        multiplier = 1_000_000
    elif re.search(r"тыс|thousand|ألف|(?<![a-z])k\b|(?<=\d)k\b", lower):
        multiplier = 1_000

    core = re.sub(r"(?i)^(?:\$|€|£|¥|usd|eur|rub|usdt)\s*", "", token)
    core = re.sub(
        r"(?i)\s*(?:млн|млрд|тыс\.?|ألف|مليون|مليار|"
        r"миллион(?:а|ов)?|миллиард(?:а|ов)?|"
        r"million|billion|thousand|[kmb]|bn|btc|eth|%|pct|"
        r"процент(?:а|ов)?)\s*$",
        "",
        core,
    ).strip()
    # thousand separators vs decimal
    if "," in core and "." in core:
        if core.rfind(",") > core.rfind("."):
            core = core.replace(".", "").replace(",", ".")
        else:
            core = core.replace(",", "")
    elif "," in core:
        parts = core.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            core = parts[0].replace(" ", "") + "." + parts[1]
        else:
            core = core.replace(",", "").replace(" ", "")
    else:
        core = core.replace(" ", "")
        if core.count(".") > 1:
            core = core.replace(".", "")

    try:
        value = float(core) * multiplier
    except ValueError:
        return None
    if value == 0:
        return None
    return _NumberHit(raw=token, value=value, kind=kind)


def extract_numbers(text: str) -> list[_NumberHit]:
    hits: list[_NumberHit] = []
    seen: set[tuple[float, str]] = set()
    scrubbed = _scrub_non_fact_noise(text)
    for match in _NUMBER_RE.finditer(scrubbed):
        parsed = _parse_number(match.group(0))
        if parsed is None:
            continue
        key = (parsed.value, parsed.kind)
        if key in seen:
            continue
        seen.add(key)
        hits.append(parsed)
    return hits


def _month_from_name(name: str) -> int | None:
    lower = name.lower().rstrip(".")
    for stem, month in _MONTHS.items():
        if lower.startswith(stem):
            return month
    # Abbreviated English: sept → september stem
    abbrev = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "sept": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    return abbrev.get(lower)


def extract_dates(text: str) -> list[_DateHit]:
    hits: list[_DateHit] = []
    seen: set[str] = set()
    scrubbed = _scrub_non_fact_noise(text)
    for match in _DATE_RE.finditer(scrubbed):
        raw = _strip_noise(match.group(0))
        if match.group("iso"):
            year_s, month_s, day_s = match.group("iso").split("-")
            hit = _DateHit(
                raw, int(month_s), int(day_s), int(year_s), f"{year_s}-{month_s}-{day_s}"
            )
        else:
            month_name = (
                match.group("month_name")
                or match.group("month_only")
                or match.group("month_abbr")
                or ""
            )
            month = _month_from_name(month_name)
            day_s = match.group("day") or match.group("day2")
            day = int(day_s) if day_s else None
            year_s = match.group("year1") or match.group("year2") or match.group("year3")
            year = int(year_s) if year_s else None
            hit = _DateHit(raw, month, day, year, f"{year or 0}-{month or 0}-{day or 0}")
        if hit.key in seen:
            continue
        seen.add(hit.key)
        hits.append(hit)
    return hits


def extract_years(text: str) -> set[int]:
    return {int(m.group(1)) for m in _YEAR_RE.finditer(text or "")}


def _looks_like_person_or_org(name: str) -> bool:
    tokens = name.split()
    if len(tokens) < 2:
        return False
    lower_tokens = [t.casefold() for t in tokens]
    if any(t in _NAME_STOP_TOKENS for t in lower_tokens):
        return False
    return True


def _who_head(raw: str) -> str:
    """Keep «Дин Чин» from «Дин Чин, аналитик Bitunix»."""
    head = (raw or "").split(",", 1)[0].strip()
    head = re.split(r"\s+[—–-]\s+", head, maxsplit=1)[0].strip()
    return _strip_noise(head)


def _is_generic_role(name: str) -> bool:
    tokens = [t for t in (name or "").casefold().split() if t]
    if not tokens:
        return True
    if len(tokens) == 1:
        return tokens[0] in _GENERIC_ROLES
    return all(t in _GENERIC_ROLES or t in _NAME_STOP_TOKENS for t in tokens)


def extract_required_who_names(facts_text: str = "") -> list[str]:
    """Must-keep people/orgs: only enrichment ``[who]``, never Title-Case body noise.

    Segment labels («Music Business») and collective roles («Economists») are
    not required anchors — that stops the endless FP allow-list treadmill.
    Non-Latin who (Arabic/CJK) cannot be verified against RU translit → skip.
    """
    names: list[str] = []
    seen: set[str] = set()
    for match in _WHO_FACT_RE.finditer(facts_text or ""):
        head = _who_head(match.group(1))
        if len(head) < 3 or head in _STOP_NAMES:
            continue
        if _is_generic_role(head) or _is_non_latin_script_name(head):
            continue
        key = head.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(head)
    return names


def _dedupe_date_hits(hits: list[_DateHit]) -> list[_DateHit]:
    seen: set[str] = set()
    out: list[_DateHit] = []
    for hit in hits:
        if hit.key in seen:
            continue
        seen.add(hit.key)
        out.append(hit)
    return out


def _dedupe_number_hits(hits: list[_NumberHit]) -> list[_NumberHit]:
    seen: set[tuple[float, str]] = set()
    out: list[_NumberHit] = []
    for hit in hits:
        key = (round(hit.value, 8), hit.kind)
        if key in seen:
            continue
        seen.add(key)
        out.append(hit)
    return out


def extract_required_dates(facts_text: str = "", fallback_corpus: str = "") -> list[_DateHit]:
    """Must-keep dates: enrichment ``[when]`` when present; else corpus minus bare months.

    Bare month tokens («May», «September») inside quotes are background noise and
    must not become missing-date findings on a RU rewrite.
    """
    when_chunks = [m.group(1).strip() for m in _WHEN_FACT_RE.finditer(facts_text or "")]
    if not when_chunks:
        when_chunks = [m.group(1).strip() for m in _WHEN_FACT_RE.finditer(fallback_corpus or "")]
    if when_chunks:
        hits: list[_DateHit] = []
        for chunk in when_chunks:
            hits.extend(extract_dates(chunk))
        return _dedupe_date_hits(hits)
    return [
        hit
        for hit in extract_dates(fallback_corpus)
        if not (hit.day is None and hit.year is None)
    ]


def extract_required_numbers(facts_text: str = "", fallback_corpus: str = "") -> list[_NumberHit]:
    """Must-keep figures: enrichment ``[number]`` when tagged; else full corpus parse.

    Quote bodies often repeat Glassnode/etc. colour — those must not become
    required anchors unless enrichment promoted them to ``[number]``.
    """
    number_chunks = [m.group(1).strip() for m in _NUMBER_FACT_RE.finditer(facts_text or "")]
    if not number_chunks:
        number_chunks = [m.group(1).strip() for m in _NUMBER_FACT_RE.finditer(fallback_corpus or "")]
    if number_chunks:
        hits: list[_NumberHit] = []
        for chunk in number_chunks:
            hits.extend(extract_numbers(chunk))
        return _dedupe_number_hits(hits)
    return extract_numbers(fallback_corpus)


def extract_names(text: str, facts_text: str = "") -> list[str]:
    """Allow-list names for invented checks (body Title-Case + who heads)."""
    names: list[str] = []
    seen: set[str] = set()

    def _add(name: str, *, from_who_fact: bool = False) -> None:
        cleaned = _who_head(name) if from_who_fact else _strip_noise(name)
        if len(cleaned) < 3 or cleaned in _STOP_NAMES:
            return
        if from_who_fact and (_is_generic_role(cleaned) or _is_non_latin_script_name(cleaned)):
            return
        if not from_who_fact and not _looks_like_person_or_org(cleaned):
            return
        key = cleaned.casefold()
        if key in seen:
            return
        seen.add(key)
        names.append(cleaned)

    for match in _WHO_FACT_RE.finditer(facts_text or ""):
        _add(match.group(1), from_who_fact=True)
    scrubbed = _scrub_non_fact_noise(text)
    for match in _NAME_EN_RE.finditer(scrubbed):
        _add(match.group(1))
    for match in _NAME_RU_RE.finditer(scrubbed):
        _add(match.group(1))
    return names


# Digraphs first (RU→Latin phonetic fold for cross-script name match).
_CYR_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("кс", "x"),
    ("дж", "j"),
    ("ж", "zh"),
    ("х", "kh"),
    ("ц", "ts"),
    ("ч", "ch"),
    ("ш", "sh"),
    ("щ", "sch"),
    ("ю", "yu"),
    ("я", "ya"),
    ("ё", "e"),
    ("й", "y"),
    ("ъ", ""),
    ("ь", ""),
)
_CYR_SINGLE = str.maketrans(
    {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "g",
        "д": "d",
        "е": "e",
        "з": "z",
        "и": "i",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "ы": "y",
        "э": "e",
    }
)


def _fold_name(value: str) -> str:
    """Normalize a person/org name for fuzzy compare (RU→Latin, punctuation out)."""
    text = (value or "").casefold().strip()
    for src, dst in _CYR_DIGRAPHS:
        text = text.replace(src, dst)
    text = text.translate(_CYR_SINGLE)
    # EN phonetic approximations toward RU news transliteration.
    # hew/ew before th→t so Matthew→mattyu ≈ Мэттью→mettyu.
    text = (
        text.replace("hew", "yu")
        .replace("kh", "h")
        .replace("th", "t")
        .replace("ph", "f")
        .replace("oo", "u")
        .replace("ee", "i")
        .replace("ie", "i")
        .replace("ck", "k")
    )
    text = re.sub(r"ew\b", "yu", text)
    text = re.sub(r"ce\b", "s", text)  # Prince→prins ≈ Принс
    text = re.sub(r"\bc", "k", text)
    text = re.sub(r"\bw", "v", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _name_match_core(name: str) -> str:
    """Strip titles / U.S. / parenthetical acronyms for org/person compare."""
    core = re.sub(r"\([^)]*\)", " ", name or "")
    core = re.sub(r"^(?:the|a|an)\s+", "", core.strip(), flags=re.I)
    core = re.sub(r"\bu\.?\s*s\.?\b\.?", " ", core, flags=re.I)
    return _strip_noise(core)


def _acronyms_from_name(name: str) -> list[str]:
    """Pull NSA from «… Agency (NSA)» or bare «The NSA» / «АНБ»."""
    found: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"\(([A-Za-zА-ЯЁа-яё]{2,8})\)", name or ""):
        token = match.group(1)
        key = token.casefold()
        if key not in seen:
            seen.add(key)
            found.append(token)
    core = _name_match_core(name)
    # Bare acronym who-facts: «The NSA», «АНБ».
    if core and re.fullmatch(r"[A-Za-zА-ЯЁа-яё]{2,8}", core):
        key = core.casefold()
        if key not in seen:
            seen.add(key)
            found.append(core)
    return found


def _acronym_covered_in_rewrite(name: str, rewrite_text: str) -> bool:
    rew_cf = (rewrite_text or "").casefold()
    folded_rewrite = _fold_name(rewrite_text)
    if not rew_cf:
        return False
    for acr in _acronyms_from_name(name):
        key = acr.casefold()
        aliases = _ORG_ACRONYM_ALIASES.get(key, frozenset({key}))
        for alias in aliases:
            if alias.casefold() in rew_cf:
                return True
            folded = _fold_name(alias)
            if folded and folded in folded_rewrite:
                return True
    return False


def _name_tokens(folded: str) -> list[str]:
    return [t for t in folded.split() if len(t) >= 2]


def _token_fuzzy_ok(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    # Surnames like Prince↔Prins land ~73 after fold; keep short threshold for them.
    threshold = (
        _NAME_FUZZY_SHORT
        if min(len(a), len(b)) <= 6
        else _NAME_FUZZY_TOKEN
    )
    return fuzz.ratio(a, b) >= threshold


def names_fuzzy_match(left: str, right: str) -> bool:
    """True when names are the same person/org under translit / typos."""
    if not left or not right:
        return False
    if left.casefold() == right.casefold():
        return True
    left_core = _name_match_core(left) or left
    right_core = _name_match_core(right) or right
    a = _fold_name(left_core)
    b = _fold_name(right_core)
    if not a or not b:
        return False
    if a == b:
        return True
    if fuzz.token_set_ratio(a, b) >= _NAME_FUZZY_FULL:
        return True
    a_tokens = _name_tokens(a)
    b_tokens = _name_tokens(b)
    if not a_tokens or not b_tokens:
        return False
    # Surname is the durable signal in EN↔RU news (Wood↔Вуд, Altman↔Альтман).
    if _token_fuzzy_ok(a_tokens[-1], b_tokens[-1]) and len(a_tokens[-1]) >= 3:
        return True
    for ta in a_tokens:
        for tb in b_tokens:
            if len(ta) >= 4 and len(tb) >= 4 and _token_fuzzy_ok(ta, tb):
                return True
    return False


def name_covered_in_rewrite(name: str, rewrite_names: list[str], rewrite_text: str) -> bool:
    """Missing-name check with exact, in-text, and fuzzy translit match."""
    if not name:
        return True
    # Non-Latin source names (Arabic who-facts) cannot block a RU rewrite.
    if _is_non_latin_script_name(name):
        return True
    rew_cf = rewrite_text.casefold()
    needle = name.casefold()
    if needle in rew_cf:
        return True
    if _acronym_covered_in_rewrite(name, rewrite_text):
        return True
    core = _name_match_core(name)
    folded_rewrite = _fold_name(rewrite_text)
    folded_core = _fold_name(core) if core else ""
    if folded_core and folded_core in folded_rewrite:
        return True
    core_cf = (core or name).casefold()
    for en, ru in _PLACE_ALIASES:
        if needle == en or core_cf == en or en in core_cf or en in needle:
            if ru in rew_cf or _fold_name(ru) in folded_rewrite:
                return True
    for other in rewrite_names:
        if names_fuzzy_match(name, other) or (core and names_fuzzy_match(core, other)):
            return True
    tokens = (core or name).split()
    if tokens:
        last = tokens[-1].casefold()
        if last in rew_cf:
            return True
        folded_last = _fold_name(tokens[-1])
        for other in rewrite_names:
            other_tokens = _name_tokens(_fold_name(other))
            if other_tokens and _token_fuzzy_ok(folded_last, other_tokens[-1]):
                return True
        # Folded last name may appear as Latin in a RU rewrite body.
        if folded_last and folded_last in folded_rewrite:
            return True
    return False


def name_supported_by_source(name: str, source_names: list[str], source_text: str) -> bool:
    """Invented-name allow-list with fuzzy match against source corpus."""
    if not name:
        return True
    if name.casefold() in source_text.casefold():
        return True
    if _acronym_covered_in_rewrite(name, source_text):
        return True
    folded_name = _fold_name(_name_match_core(name) or name)
    folded_source = _fold_name(source_text)
    src_cf = source_text.casefold()
    for en, ru in _PLACE_ALIASES:
        if folded_name in _fold_name(ru) or folded_name in _fold_name(en) or en in name.casefold():
            if _fold_name(en) in folded_source or _fold_name(ru) in folded_source:
                return True
            if en in src_cf or ru in src_cf:
                return True
    for other in source_names:
        if names_fuzzy_match(name, other):
            return True
    tokens = (_name_match_core(name) or name).split()
    if tokens and tokens[-1].casefold() in src_cf:
        return True
    folded_last = _fold_name(tokens[-1]) if tokens else ""
    if folded_last and folded_last in folded_source:
        return True
    for other in source_names:
        other_tokens = _name_tokens(_fold_name(other))
        if other_tokens and folded_last and _token_fuzzy_ok(folded_last, other_tokens[-1]):
            return True
    return False


def _number_severity(hit: _NumberHit) -> str:
    """Only money/crypto/percent block publication when missing."""
    if hit.kind in {"money", "crypto", "percent"}:
        return "critical"
    return "warning"


def _has_magnitude_suffix(raw: str) -> bool:
    return bool(
        re.search(
            r"(?i)(?:млн|млрд|миллион|миллиард|million|billion|thousand|"
            r"ألف|مليون|مليار|(?<![a-z])(?:k|m|bn)\b|(?<=\d)[kmb]\b)",
            raw or "",
        )
    )


def _is_non_latin_script_name(name: str) -> bool:
    """Arabic/CJK/etc. names cannot be verified against RU/EN transliteration."""
    letters = [c for c in (name or "") if c.isalpha()]
    if not letters:
        return False
    latin_or_cyr = sum(
        1
        for c in letters
        if ("a" <= c.lower() <= "z") or ("\u0400" <= c <= "\u04FF")
    )
    return latin_or_cyr / len(letters) < 0.5


def _source_is_mostly_non_latin(text: str) -> bool:
    """True when the wire story is Arabic/CJK — RU names are transliterations."""
    letters = [c for c in (text or "") if c.isalpha()]
    if len(letters) < 40:
        return False
    latin_or_cyr = sum(
        1
        for c in letters
        if ("a" <= c.lower() <= "z") or ("\u0400" <= c <= "\u04FF")
    )
    return latin_or_cyr / len(letters) < 0.35


def _same_significant_digits(a: float, b: float) -> bool:
    """Shared mantissa prefix — need ≥2 digits so day «1» ≠ «$1,07 млрд»."""
    if a <= 0 or b <= 0:
        return False
    sa = f"{a:.12g}".replace(".", "").lstrip("0")
    sb = f"{b:.12g}".replace(".", "").lstrip("0")
    if not sa or not sb:
        return False
    prefix = min(4, len(sa), len(sb))
    if prefix < 2:
        return False
    return sa[:prefix] == sb[:prefix]


def _kinds_compatible_for_distortion(a: _NumberHit, b: _NumberHit) -> bool:
    """Bare day/count must not pair with money/$0.80 as «magnitude distortion»."""
    if a.kind == b.kind:
        return True
    moneyish = {"money", "crypto"}
    if a.kind in moneyish and b.kind in moneyish:
        return True
    # Truncated money without suffix is tagged plain — allow vs money only
    # when the plain side is not a tiny calendar-like integer.
    if {a.kind, b.kind} <= {"money", "plain"}:
        plain = a if a.kind == "plain" else b
        if plain.value >= 100:
            return True
    return False


def _is_magnitude_distortion(a: float, b: float) -> bool:
    if a <= 0 or b <= 0 or a == b:
        return False
    hi, lo = (a, b) if a > b else (b, a)
    ratio = hi / lo
    log_ratio = math.log10(ratio)
    power = round(log_ratio)
    if power < 1:
        return False
    if abs(log_ratio - power) > 0.08:
        return False
    return _same_significant_digits(a, b)


def _numbers_match(a: _NumberHit, b: _NumberHit) -> bool:
    """Value-first match: kind differences (971 vs 971%) do not block."""
    if abs(a.value - b.value) <= max(1e-9, max(a.value, b.value) * 1e-9):
        return True
    # Truncated money only: "$236.8 million" ↔ "$236,8" (no suffix on rewrite).
    # Do NOT treat "$85 000" ↔ "$85 000 000" as a match — that is magnitude distortion.
    # Integer "$13" must not claim "$13 млрд" (that used to eat the real $13B hit).
    hi, lo = (a, b) if a.value > b.value else (b, a)
    if hi.kind == "money" and lo.kind in {"money", "plain"}:
        if _has_magnitude_suffix(hi.raw) and not _has_magnitude_suffix(lo.raw):
            lo_truncated = bool(re.search(r"[.,]\d", lo.raw)) or (
                abs(lo.value - round(lo.value)) > 1e-9
            )
            if not lo_truncated:
                return False
            for scale in (1_000.0, 1_000_000.0, 1_000_000_000.0):
                if abs(hi.value - lo.value * scale) <= max(1e-6 * hi.value, 1e-3):
                    return True
    return False


def _date_covers(src: _DateHit, rew: _DateHit) -> bool:
    """True when rewrite date adequately covers a required source date."""
    if src.month and rew.month and src.month != rew.month:
        return False
    # Month-only source ("September") is covered by any day in that month.
    if src.day is None and src.year is None:
        return bool(src.month and rew.month == src.month)
    if src.day and rew.day and src.day != rew.day:
        return False
    if src.year and rew.year and src.year != rew.year:
        return False
    # Source without year, rewrite adds year — OK if months(/days) align.
    if src.year is None and rew.year is not None:
        return True
    return True


def _date_missing_severity(hit: _DateHit) -> str:
    # Bare month name in source ("September") is too weak to block a draft.
    if hit.day is None and hit.year is None:
        return "warning"
    return "critical"


def find_direction_inversions(*, source_text: str, rewrite_text: str) -> list[dict]:
    """Flag narrow antonym flips (overbought↔oversold, long↔short)."""
    findings: list[dict] = []
    src = (source_text or "").casefold()
    rew = (rewrite_text or "").casefold()
    for left, right in _DIRECTION_PAIRS:
        left_cf, right_cf = left.casefold(), right.casefold()
        if left_cf in src and right_cf in rew and left_cf not in rew:
            findings.append(
                finding(
                    severity="critical",
                    message=f"инверсия смысла: в источнике «{left}», в рерайте «{right}»",
                    source_span=left,
                    rewrite_span=right,
                    category="direction",
                )
            )
        elif right_cf in src and left_cf in rew and right_cf not in rew:
            findings.append(
                finding(
                    severity="critical",
                    message=f"инверсия смысла: в источнике «{right}», в рерайте «{left}»",
                    source_span=right,
                    rewrite_span=left,
                    category="direction",
                )
            )
    return findings


def compare_facts(
    *,
    source_text: str,
    rewrite_text: str,
    facts_text: str = "",
    required_text: str | None = None,
) -> dict[str, dict]:
    """Run filters 1–3 and return filter result dicts plus coverage metadata.

    ``required_text`` (enrichment critical subset) is the must-keep set for
    missing/distorted checks. Full ``source_text`` remains the allow-list for
    invented checks so a long multi-article cluster does not require every
    figure from every wire story in a ~2k rewrite.
    """
    required_corpus = (required_text or "").strip() or source_text
    # Missing numbers/dates: prefer [number]/[when] tags inside the critical
    # corpus (quality_gate_required_facts). Names stay [who] from full facts.
    req_numbers = extract_required_numbers(required_corpus, required_corpus)
    req_dates = extract_required_dates(required_corpus, required_corpus)
    req_names = extract_required_who_names(facts_text)
    # Invented: anything in the rewrite must appear somewhere in the sources.
    src_numbers = extract_numbers(source_text)
    rew_numbers = extract_numbers(rewrite_text)
    src_dates = extract_dates(source_text)
    rew_dates = extract_dates(rewrite_text)
    src_names = extract_names(source_text, facts_text)
    rew_names = extract_names(rewrite_text, "")

    missing_findings: list[dict] = []
    invented_findings: list[dict] = []
    distorted_findings: list[dict] = []

    # --- numbers: missing/distorted against required set ---
    matched_req_number_idxs: set[int] = set()
    matched_rew_for_req: set[int] = set()

    for i, src in enumerate(req_numbers):
        for j, rew in enumerate(rew_numbers):
            if j in matched_rew_for_req:
                continue
            if _numbers_match(src, rew):
                matched_req_number_idxs.add(i)
                matched_rew_for_req.add(j)
                break

    for i, src in enumerate(req_numbers):
        if i in matched_req_number_idxs:
            continue
        for j, rew in enumerate(rew_numbers):
            if j in matched_rew_for_req:
                continue
            if _kinds_compatible_for_distortion(src, rew) and _is_magnitude_distortion(
                src.value, rew.value
            ):
                distorted_findings.append(
                    finding(
                        severity="critical",
                        message=f"искажена цифра: «{src.raw}» → «{rew.raw}»",
                        source_span=src.raw,
                        rewrite_span=rew.raw,
                    )
                )
                matched_req_number_idxs.add(i)
                matched_rew_for_req.add(j)
                break

    for i, src in enumerate(req_numbers):
        if i in matched_req_number_idxs:
            continue
        # Plain counts (article length, tweet IDs already filtered) are advisory.
        if src.kind == "plain":
            continue
        missing_findings.append(
            finding(
                severity=_number_severity(src),  # type: ignore[arg-type]
                message=f"пропала цифра: «{src.raw}»",
                source_span=src.raw,
                rewrite_span="",
            )
        )

    # Invented numbers: must appear in the full source corpus, not only required.
    matched_rew_in_sources: set[int] = set()
    for j, rew in enumerate(rew_numbers):
        for src in src_numbers:
            if _numbers_match(src, rew):
                matched_rew_in_sources.add(j)
                break
            if _kinds_compatible_for_distortion(src, rew) and _is_magnitude_distortion(
                src.value, rew.value
            ):
                # Distortion vs a non-required source figure is still invented/wrong.
                matched_rew_in_sources.add(j)
                distorted_findings.append(
                    finding(
                        severity="critical",
                        message=f"искажена цифра: «{src.raw}» → «{rew.raw}»",
                        source_span=src.raw,
                        rewrite_span=rew.raw,
                    )
                )
                break
    for j, rew in enumerate(rew_numbers):
        if j in matched_rew_in_sources:
            continue
        if rew.kind == "plain":
            continue
        sev = "critical" if rew.kind in {"money", "crypto", "percent"} else "warning"
        invented_findings.append(
            finding(
                severity=sev,  # type: ignore[arg-type]
                message=f"этого нет в источнике: «{rew.raw}»",
                source_span="",
                rewrite_span=rew.raw,
            )
        )

    # --- dates: missing/distorted against required set ---
    matched_req_dates: set[int] = set()
    matched_rew_dates_for_req: set[int] = set()
    source_years = extract_years(source_text) | extract_years(required_corpus)

    for i, src in enumerate(req_dates):
        for j, rew in enumerate(rew_dates):
            if j in matched_rew_dates_for_req:
                continue
            if not _date_covers(src, rew):
                continue
            # Same month/day but wrong year → distortion (when both have years).
            if (
                src.year is not None
                and rew.year is not None
                and src.year != rew.year
                and (src.month is None or src.month == rew.month)
                and (src.day is None or src.day == rew.day)
            ):
                distorted_findings.append(
                    finding(
                        severity="critical",
                        message=f"искажена дата: «{src.raw}» → «{rew.raw}»",
                        source_span=src.raw,
                        rewrite_span=rew.raw,
                    )
                )
                matched_req_dates.add(i)
                matched_rew_dates_for_req.add(j)
                break
            matched_req_dates.add(i)
            matched_rew_dates_for_req.add(j)
            break

    for i, src in enumerate(req_dates):
        if i in matched_req_dates:
            continue
        missing_findings.append(
            finding(
                severity=_date_missing_severity(src),  # type: ignore[arg-type]
                message=f"пропала дата: «{src.raw}»",
                source_span=src.raw,
            )
        )

    matched_rew_dates_in_sources: set[int] = set()
    for j, rew in enumerate(rew_dates):
        covered = False
        for src in src_dates:
            if _date_covers(src, rew) or _date_covers(rew, src):
                # Year added in rewrite is OK if that year exists in source corpus.
                if rew.year is not None and src.year is None:
                    if rew.year in source_years:
                        covered = True
                        break
                    # Year not in corpus → invent/distort below.
                    continue
                if (
                    src.year is not None
                    and rew.year is not None
                    and src.year != rew.year
                    and (src.month is None or rew.month is None or src.month == rew.month)
                ):
                    distorted_findings.append(
                        finding(
                            severity="critical",
                            message=f"искажена дата: «{src.raw}» → «{rew.raw}»",
                            source_span=src.raw,
                            rewrite_span=rew.raw,
                        )
                    )
                    covered = True
                    break
                covered = True
                break
        if covered:
            matched_rew_dates_in_sources.add(j)
        elif rew.year is not None and rew.year in source_years and rew.month is None:
            # Bare year that already appears in sources.
            matched_rew_dates_in_sources.add(j)

    for j, rew in enumerate(rew_dates):
        if j in matched_rew_dates_in_sources:
            continue
        # Invented year (e.g. 2023 when sources only have 2026).
        if rew.year is not None and rew.year not in source_years:
            invented_findings.append(
                finding(
                    severity="critical",
                    message=f"этого нет в источнике: «{rew.raw}»",
                    rewrite_span=rew.raw,
                )
            )
            continue
        invented_findings.append(
            finding(
                severity="critical",
                message=f"этого нет в источнике: «{rew.raw}»",
                rewrite_span=rew.raw,
            )
        )

    # Standalone year tokens in rewrite that never appear in sources.
    rewrite_years = extract_years(rewrite_text)
    for year in sorted(rewrite_years - source_years):
        invented_findings.append(
            finding(
                severity="critical",
                message=f"этого нет в источнике: «{year}»",
                rewrite_span=str(year),
                category="invented_year",
            )
        )

    # Direction inversions (narrow antonym pairs).
    distorted_findings.extend(
        find_direction_inversions(source_text=source_text, rewrite_text=rewrite_text)
    )

    # --- names: missing against required; invented against full sources ---
    matched_req_names = 0
    for name in req_names:
        if name_covered_in_rewrite(name, rew_names, rewrite_text):
            matched_req_names += 1
            continue
        missing_findings.append(
            finding(
                severity="critical",
                message=f"пропало имя: «{name}»",
                source_span=name,
            )
        )

    source_non_latin = _source_is_mostly_non_latin(source_text)
    for name in rew_names:
        if name_supported_by_source(name, src_names, source_text):
            continue
        # Arabic/CJK wires: RU person names are expected transliterations.
        if source_non_latin:
            continue
        # Bilingual rewrites often transliterate EN orgs into RU (and vice versa);
        # treat unmatched names as editorial warnings, not dead-letter blockers.
        invented_findings.append(
            finding(
                severity="warning",
                message=f"этого нет в источнике: «{name}»",
                rewrite_span=name,
            )
        )

    # Anchor coverage: money/crypto/percent + required names. Catches fluff
    # rewrites that drop almost all concrete facts while staying on-topic.
    anchor_numbers = [n for n in req_numbers if n.kind in {"money", "crypto", "percent"}]
    matched_anchor_numbers = 0
    for i, src in enumerate(req_numbers):
        if src.kind not in {"money", "crypto", "percent"}:
            continue
        if i in matched_req_number_idxs:
            matched_anchor_numbers += 1
    anchor_total = len(anchor_numbers) + len(req_names)
    anchor_matched = matched_anchor_numbers + matched_req_names
    coverage_pct = round(100 * anchor_matched / anchor_total) if anchor_total else 100
    if anchor_total >= _COVERAGE_MIN_ANCHORS and coverage_pct < _COVERAGE_FLOOR_PCT:
        missing_findings.append(
            finding(
                severity="critical",
                message=(
                    f"низкое покрытие фактов оригинала: {coverage_pct}% "
                    f"({anchor_matched}/{anchor_total} имён и ключевых цифр)"
                ),
                category="entity_coverage",
            )
        )

    coverage_base = len(req_numbers) + len(req_dates) + len(req_names)
    missing = filter_result(missing_findings)
    missing["source_entity_count"] = coverage_base
    missing["entity_coverage_pct"] = coverage_pct
    missing["entity_coverage_matched"] = anchor_matched
    missing["entity_coverage_total"] = anchor_total
    return {
        "missing": missing,
        "invented": filter_result(invented_findings),
        "distorted": filter_result(distorted_findings),
        "_coverage_base": coverage_base,
    }
