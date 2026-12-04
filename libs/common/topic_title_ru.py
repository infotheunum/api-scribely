"""Ensure active-topic card titles are Russian (Wave B)."""

from __future__ import annotations

import logging
import os
import re

import httpx

logger = logging.getLogger(__name__)

_CYR = re.compile(r"[А-Яа-яЁё]")
_LAT = re.compile(r"[A-Za-z]")
# Letters only for ratio (ignore digits, tickers, punctuation).
_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")

DEFAULT_TITLE_TRANSLATE_MODEL = "gpt-4.1-mini"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

_SYSTEM = (
    "You translate news headlines into Russian for a newsroom UI. "
    "Keep company names, tickers, and proper nouns. "
    "Return ONLY the Russian headline, no quotes or commentary."
)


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
        "max_completion_tokens": 120,
        "temperature": 0.2,
    }
    # gpt-4.1-mini uses max_tokens on some accounts; try max_completion_tokens first
    # but 4.1 family often wants max_tokens — send both-compatible via max_tokens for mini.
    if "gpt-5" not in mid and not mid.startswith("o"):
        payload.pop("max_completion_tokens", None)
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
) -> str:
    """Return a Russian card title; keep original if already RU or translate fails."""
    raw = (title or "").strip()
    if not raw:
        return raw
    if is_predominantly_russian(raw):
        return raw
    if not translate:
        return raw
    try:
        ru = translate_title_to_ru(raw)
        if is_predominantly_russian(ru) or _CYR.search(ru):
            logger.info("active_topic title translated ok chars=%s", len(ru))
            return ru
        logger.warning("active_topic title translate not russian enough; keep original")
        return raw
    except Exception as exc:
        logger.warning("active_topic title translate failed: %s", exc)
        return raw
