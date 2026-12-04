"""Deterministic sponsored / partner-content detection (editorial Dec 2026).

LLM enrich often misses page-level «Sponsored» badges that never appear in
the RSS excerpt. Scan raw HTML + body/title before rewrite and quarantine.

HTML must not treat ``rel="sponsored"`` on ad iframes as article sponsorship —
Help Net Security (and peers) put that on every page banner. Prefer visible
badge text and article-level class/meta markers.

Also ignore site chrome that appears on every article:
- Al Jazeera nav «Sponsored Content» → ``/sponsored/``
- TechCrunch mega-menu «Partner Content» → ``/sponsored/``
"""

from __future__ import annotations

import re

# Closed marker set for title / RSS / extracted body (not a growing FP dump).
_TEXT_SPONSOR_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        # Prefer multi-word badges; avoid bare mid-body «Sponsored» sidebar leaks.
        r"\bsponsored\s+(?:content|post|article|story)\b",
        r"(?m)^\s*sponsored\b",
        r"\badvertorial\b",
        r"\bpartner(?:'s)?\s+content\b",
        r"\bpaid\s+content\b",
        r"\bpaid\s+post\b",
        r"\bpresented\s+by\b",
        # Do NOT match bare «in partnership with» — normal news copy (Nvidia/Senate…).
        r"\bbrought\s+to\s+you\s+by\b",
        r"\bbrand\s+voice\b",
        r"\bpromoted\s+content\b",
        r"спонсорск\w*",
        r"партн[её]рск\w*\s+материал\w*",
        r"нативн\w*\s+реклам\w*",
        r"рекламн\w*\s+материал\w*",
        r"материал\w*\s+партн[её]ра",
        # Injected by fulltext when the badge lived only in HTML chrome.
        r"\[COMPLIANCE:\s*sponsored_or_partner",
    )
)

# Visible badges / article meta in raw HTML (not ``rel=sponsored`` ad links).
_HTML_SPONSOR_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r">\s*Sponsored(?:\s+Content)?\s*<",
        r">\s*Advertorial\s*<",
        r">\s*Partner(?:'s)?\s+Content\s*<",
        r">\s*Paid\s+(?:Content|Post|Partner\s+Content)\s*<",
        r">\s*Presented\s+by\b[^<]{0,80}<",
        r">\s*Brand\s+Voice\s*<",
        r">\s*Promoted\s+Content\s*<",
        r">\s*Спонсорск\w*\s*<",
        r">\s*Партн[её]рск\w*\s+материал\w*\s*<",
        r">\s*Рекламн\w*\s+материал\w*\s*<",
        r'class=["\'][^"\']*\b(?:'
        r"sponsored-post|is-sponsored|sponsor-label|sponsored-label|"
        r"sponsored-article|sponsored-content|partner-content|advertorial"
        r")\b",
        r'"isSponsored"\s*:\s*true',
        r'"@type"\s*:\s*"Advertorial"',
    )
)

# Drop script/style — page-type enums often list "Sponsored Post".
_SCRIPT_STYLE = re.compile(r"(?is)<(?:script|style)\b[^>]*>.*?</(?:script|style)>")
# Global chrome that must not count as «this article is sponsored».
_NAV_FOOTER = re.compile(r"(?is)<(?:nav|footer)\b[^>]*>.*?</(?:nav|footer)>")
# Hub index links («Sponsored Content» / «Partner Content» → /sponsored/).
_SPONSORED_HUB_LINK = re.compile(r'(?is)<a\b[^>]*\bhref=["\'][^"\']*/sponsored/?["\'][^>]*>.*?</a>')
# Al Jazeera (and peers) duplicate menu items outside <nav>.
_MENU_ITEM = re.compile(r"(?is)<li\b[^>]*(?:menu__item|sub-menu-item)[^>]*>.*?</li>")
# TechCrunch WP mega-menu wraps hub links in <p class="…mega-menu-link">.
_MEGA_MENU_LINK = re.compile(r"(?is)<p\b[^>]*\b(?:mega-menu-link|menu-utility)[^>]*>.*?</p>")

COMPLIANCE_SPONSOR_PREFIX = "[COMPLIANCE: sponsored_or_partner"


def find_sponsor_marker(text: str | None) -> str | None:
    """Return the matched span if plain text / body looks sponsored."""
    if not text:
        return None
    for pattern in _TEXT_SPONSOR_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


def text_looks_sponsored(*parts: str | None) -> bool:
    """True when any non-empty part carries a deterministic sponsor marker."""
    blob = "\n".join(part for part in parts if isinstance(part, str) and part.strip())
    return find_sponsor_marker(blob) is not None


def _html_for_sponsor_scan(html: str) -> str:
    """Remove chrome/hub links so site-wide Partner/Sponsored nav is ignored."""
    cleaned = _SCRIPT_STYLE.sub(" ", html)
    cleaned = _NAV_FOOTER.sub(" ", cleaned)
    cleaned = _MENU_ITEM.sub(" ", cleaned)
    cleaned = _MEGA_MENU_LINK.sub(" ", cleaned)
    cleaned = _SPONSORED_HUB_LINK.sub(" ", cleaned)
    return cleaned


def find_sponsor_marker_in_html(html: str | None) -> str | None:
    """Return a visible/article-level sponsor badge from raw HTML, if any."""
    if not html:
        return None
    cleaned = _html_for_sponsor_scan(html)
    for pattern in _HTML_SPONSOR_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            # Prefer the human-readable token inside the match.
            snippet = match.group(0)
            # Badge patterns often match «>Sponsored<» — strip brackets, not only tags.
            plain = re.sub(r"[<>]", " ", snippet)
            plain = re.sub(r"\s+", " ", plain).strip()
            text_hit = find_sponsor_marker(plain)
            return (text_hit or plain or snippet.strip())[:80]
    return None


def with_sponsor_compliance_prefix(body: str, evidence: str) -> str:
    """Keep a machine-readable sponsor hit after HTML chrome is stripped."""
    prefix = f"{COMPLIANCE_SPONSOR_PREFIX} — «{evidence}»]"
    body = (body or "").strip()
    if COMPLIANCE_SPONSOR_PREFIX in body:
        return body
    if not body:
        return prefix
    return f"{prefix}\n\n{body}"
