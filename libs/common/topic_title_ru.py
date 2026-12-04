"""Ensure active-topic card titles are Russian (Wave B)."""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import OrderedDict

import httpx

logger = logging.getLogger(__name__)

_CYR = re.compile(r"[А-Яа-яЁё]")
_LAT = re.compile(r"[A-Za-z]")
# Letters only for ratio (ignore digits, tickers, punctuation).
_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")

DEFAULT_TITLE_TRANSLATE_MODEL = "gpt-4.1-mini"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_CACHE_MAX = 500

_SYSTEM = (
    "You translate news headlines into Russian for a newsroom UI. "
    "Source language may be English, German, or any other Latin-script language. "
    "Keep company names, tickers (BTC, DAX), and proper nouns. "
    "Return ONLY the Russian headline, no quotes or commentary."
)

# Process-local LRU: same EN headline across hourly rebuilds → no second bill.
_title_cache: OrderedDict[str, str] = OrderedDict()
_title_cache_lock = threading.Lock()
_title_cache_stats = {"hit": 0, "miss": 0, "skip_ru": 0}


def cyrillic_letter_ratio(text: str) -> float:
    letters = _LETTER.findall(text or "")
    if not letters:
        return 0.0
    cyr = sum(1 for ch in letters if _CYR.match(ch))
    return cyr / len(letters)


def is_predominantly_russian(text: str, *, min_ratio: float = 0.45) -> bool:
    """True when the title is already mostly Cyrillic — skip translate."""
    raw = (text or "").strip()
    if not raw:
        return False
    if not _CYR.search(raw):
        return False
    return cyrillic_letter_ratio(raw) >= min_ratio


def _norm_title_key(title: str) -> str:
    return " ".join((title or "").casefold().split())


def cache_get(title: str) -> str | None:
    key = _norm_title_key(title)
    if not key:
        return None
    with _title_cache_lock:
        ru = _title_cache.get(key)
        if ru is None:
            return None
        _title_cache.move_to_end(key)
        _title_cache_stats["hit"] += 1
        return ru


def cache_put(source_title: str, ru_title: str) -> None:
    key = _norm_title_key(source_title)
    ru = (ru_title or "").strip()
    if not key or not ru:
        return
    with _title_cache_lock:
        _title_cache[key] = ru
        _title_cache.move_to_end(key)
        while len(_title_cache) > _CACHE_MAX:
            _title_cache.popitem(last=False)


def cache_stats() -> dict[str, int]:
    with _title_cache_lock:
        return {
            **_title_cache_stats,
            "size": len(_title_cache),
        }


def clear_title_cache() -> None:
    with _title_cache_lock:
        _title_cache.clear()
        _title_cache_stats["hit"] = 0
        _title_cache_stats["miss"] = 0
        _title_cache_stats["skip_ru"] = 0


def translate_title_to_ru(
    title: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 20.0,
) -> str:
    """Cheap OpenAI title-only translate. Raises on transport/API failure."""
    key = (api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY missing for title translate")
    env_model = os.environ.get("ACTIVE_TOPICS_TITLE_MODEL")
    mid = (model or env_model or DEFAULT_TITLE_TRANSLATE_MODEL).strip()
    payload = {
        "model": mid,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": title.strip()},
        ],
        "temperature": 0.2,
    }
    # gpt-4.1-mini / classic chat models use max_tokens; gpt-5 / o-series do not.
    if "gpt-5" in mid or mid.startswith("o"):
        payload["max_completion_tokens"] = 120
    else:
        payload["max_tokens"] = 120

    response = httpx.post(
        OPENAI_CHAT_URL,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"]
    out = str(content or "").strip().strip('"').strip("'")
    if not out:
        raise RuntimeError("empty title translate")
    return out


def ensure_ru_topic_title(
    title: str,
    *,
    translate: bool = True,
    reuse_ru: str | None = None,
) -> str:
    """Return a Russian card title; keep original if already RU or translate fails.

    reuse_ru: prior RU title for the same story (from last snapshot) — no LLM.
    """
    raw = (title or "").strip()
    if not raw:
        return raw
    if is_predominantly_russian(raw):
        with _title_cache_lock:
            _title_cache_stats["skip_ru"] += 1
        return raw
    if reuse_ru and is_predominantly_russian(reuse_ru):
        cache_put(raw, reuse_ru.strip())
        return reuse_ru.strip()
    cached = cache_get(raw)
    if cached:
        return cached
    if not translate:
        return raw
    with _title_cache_lock:
        _title_cache_stats["miss"] += 1
    try:
        ru = translate_title_to_ru(raw)
        if is_predominantly_russian(ru) or _CYR.search(ru):
            cache_put(raw, ru)
            logger.info("active_topic title translated ok chars=%s", len(ru))
            return ru
        logger.warning("active_topic title translate not russian enough; keep original")
        return raw
    except Exception as exc:
        logger.warning("active_topic title translate failed: %s", exc)
        return raw
