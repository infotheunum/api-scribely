"""Ensure active-topic card titles are Russian (any source language → RU).

LLM keys live on rewrite; worker/api often have none. Flow:
1) local OpenAI/Qwen keys from env (if present);
2) else gRPC TranslateTitle → rewrite (where paid keys always are).
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_CYR = re.compile(r"[А-Яа-яЁё]")
_LAT = re.compile(r"[A-Za-zÄÖÜäöüß]")
# Letters only for ratio (ignore digits, tickers, punctuation).
_LETTER = re.compile(r"[A-Za-zÄÖÜäöüßА-Яа-яЁё]")

DEFAULT_TITLE_TRANSLATE_MODEL = "gpt-4.1-mini"
DEFAULT_QWEN_TITLE_MODEL = "qwen-plus"
DEFAULT_QWEN_BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_CACHE_MAX = 500

_SYSTEM = (
    "You translate news headlines into Russian for a newsroom UI. "
    "The source may be English, German, French, Spanish, Chinese, or any other language. "
    "Keep company names, tickers (BTC, DAX), and proper nouns. "
    "Return ONLY the Russian headline, no quotes or commentary."
)

# Process-local LRU: same headline across hourly rebuilds → no second bill.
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


def _iter_chat_backends(
    *,
    api_key: str | None = None,
    model: str | None = None,
    openai_api_key: str | None = None,
    qwen_api_key: str | None = None,
    qwen_base_url: str | None = None,
    qwen_model: str | None = None,
) -> Iterator[tuple[str, str, str, str]]:
    """Yield (provider, api_key, chat_completions_url, model)."""
    forced = (api_key or "").strip()
    env_model = (os.environ.get("ACTIVE_TOPICS_TITLE_MODEL") or "").strip()
    openai_mid = (model or env_model or DEFAULT_TITLE_TRANSLATE_MODEL).strip()
    openai_key = forced or (openai_api_key or os.environ.get("OPENAI_API_KEY", "")).strip()
    if openai_key:
        yield ("openai", openai_key, OPENAI_CHAT_URL, openai_mid)

    if forced:
        return

    qwen_key = (qwen_api_key or "").strip() or (
        os.environ.get("QWEN_API_KEY") or os.environ.get("DASHSCOPE_API_KEY") or ""
    ).strip()
    if qwen_key:
        base = (
            (qwen_base_url or "").strip()
            or (os.environ.get("QWEN_BASE_URL") or "").strip()
            or DEFAULT_QWEN_BASE_URL
        ).rstrip("/")
        q_mid = (
            (qwen_model or "").strip()
            or (os.environ.get("QWEN_MODEL") or "").strip()
            or DEFAULT_QWEN_TITLE_MODEL
        )
        yield ("qwen", qwen_key, f"{base}/chat/completions", q_mid)


def _normalize_source_lang(source_lang: str | None) -> str | None:
    lang = (source_lang or "").strip().lower().replace("_", "-")
    if not lang or lang in {"und", "unknown", "null"}:
        return None
    # RawItem/Source store ISO-ish codes: en, de, ru, zh-cn…
    primary = lang.split("-", 1)[0]
    return primary or None


def _user_prompt_for_title(title: str, *, source_lang: str | None) -> str:
    raw = title.strip()
    lang = _normalize_source_lang(source_lang)
    if lang and lang != "ru":
        return f"Source language: {lang}\n\n{raw}"
    if lang == "ru":
        return f"Source language: ru (verify / keep Russian)\n\n{raw}"
    return raw


def _chat_translate(
    *,
    provider: str,
    api_key: str,
    url: str,
    model: str,
    title: str,
    timeout: float,
    source_lang: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": _user_prompt_for_title(title, source_lang=source_lang),
            },
        ],
        "temperature": 0.2,
    }
    mid = model.lower()
    if mid.startswith(("gpt-5", "o1", "o3", "o4")):
        payload["max_completion_tokens"] = 120
    else:
        payload["max_tokens"] = 120

    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"]
    out = str(content or "").strip().strip('"').strip("'")
    if not out:
        raise RuntimeError(f"empty title translate ({provider})")
    return out


def translate_title_to_ru(
    title: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 20.0,
    openai_api_key: str | None = None,
    qwen_api_key: str | None = None,
    qwen_base_url: str | None = None,
    qwen_model: str | None = None,
    source_lang: str | None = None,
) -> str:
    """Translate one headline to RU via OpenAI and/or Qwen. Raises if all fail."""
    errors: list[str] = []
    for provider, key, url, mid in _iter_chat_backends(
        api_key=api_key,
        model=model,
        openai_api_key=openai_api_key,
        qwen_api_key=qwen_api_key,
        qwen_base_url=qwen_base_url,
        qwen_model=qwen_model,
    ):
        try:
            out = _chat_translate(
                provider=provider,
                api_key=key,
                url=url,
                model=mid,
                title=title,
                timeout=timeout,
                source_lang=source_lang,
            )
            logger.info(
                "active_topic title translated via %s model=%s source_lang=%s",
                provider,
                mid,
                _normalize_source_lang(source_lang) or "-",
            )
            return out
        except Exception as exc:
            errors.append(f"{provider}: {exc}")
            logger.warning("active_topic title translate %s failed: %s", provider, exc)
    if not errors:
        raise RuntimeError(
            "no LLM key for title translate "
            "(set OPENAI_API_KEY / QWEN_API_KEY on this service, or use rewrite gRPC)"
        )
    raise RuntimeError("; ".join(errors))


def translate_title_via_rewrite(
    title: str,
    *,
    stub: Any | None = None,
    timeout: float = 20.0,
    source_lang: str | None = None,
) -> str:
    """Ask rewrite (where LLM keys live) to translate one headline to RU."""
    from scribely.rewrite.v1 import rewrite_pb2

    own_channel = None
    client = stub
    if client is None:
        from common.grpc_client import build_rewrite_channel, rewrite_stub
        from common.settings import CommonSettings

        own_channel = build_rewrite_channel(CommonSettings())
        client = rewrite_stub(own_channel)
    try:
        resp = client.TranslateTitle(
            rewrite_pb2.TranslateTitleRequest(
                title=title.strip(),
                target_lang="ru",
                source_lang=_normalize_source_lang(source_lang) or "",
            ),
            timeout=timeout,
        )
        out = str(getattr(resp, "title", "") or "").strip()
        if not out:
            raise RuntimeError("empty TranslateTitle response")
        return out
    finally:
        if own_channel is not None:
            own_channel.close()


def ensure_ru_topic_title(
    title: str,
    *,
    translate: bool = True,
    reuse_ru: str | None = None,
    rewrite_stub: Any | None = None,
    source_lang: str | None = None,
) -> str:
    """Return a Russian card title; keep original only if already RU or all paths fail.

    reuse_ru: prior RU title for the same story (from last snapshot) — no LLM.
    rewrite_stub: optional live RewriteService stub (avoids per-title channel).
    source_lang: RawItem/Source.language (en|de|ru|…) for the LLM hint.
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

    lang = _normalize_source_lang(source_lang)
    ru: str | None = None
    local_err: Exception | None = None
    try:
        ru = translate_title_to_ru(raw, source_lang=lang)
    except Exception as exc:
        local_err = exc
        try:
            ru = translate_title_via_rewrite(
                raw, stub=rewrite_stub, source_lang=lang
            )
        except Exception as grpc_exc:
            logger.error(
                "active_topic title translate failed local=%s grpc=%s "
                "source_lang=%s title=%r",
                local_err,
                grpc_exc,
                lang or "-",
                raw[:120],
            )
            return raw

    if ru and (is_predominantly_russian(ru) or _CYR.search(ru)):
        cache_put(raw, ru)
        return ru
    logger.warning("active_topic title translate not russian enough; keep original")
    return raw
