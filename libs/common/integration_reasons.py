from __future__ import annotations

import re

from common.rewrite_body_limits import BODY_MIN_CHARS

# Machine-readable codes returned to api.theunum.io cron (integrations API).

REASON_OK = "ok"
REASON_QUEUE_EMPTY = "queue_empty"
REASON_PIPELINE_DEGRADED = "pipeline_degraded"
REASON_OPENROUTER_KEYS_EXHAUSTED = "openrouter_keys_exhausted"
REASON_OPENROUTER_RATE_LIMITED = "openrouter_rate_limited"
REASON_OPENROUTER_PAYMENT_REQUIRED = "openrouter_payment_required"
REASON_OPENROUTER_AUTH_FAILED = "openrouter_auth_failed"
REASON_OPENROUTER_NO_KEYS = "openrouter_no_keys_configured"
REASON_REWRITE_VALIDATION_FAILED = "rewrite_validation_failed"
REASON_REWRITE_BODY_TOO_SHORT = "rewrite_body_too_short"
REASON_DISPATCH_DISABLED = "dispatch_disabled"
REASON_INGESTION_DISABLED = "ingestion_disabled"
REASON_REWRITE_UNAVAILABLE = "rewrite_unavailable"
REASON_GENERATION_OUTSIDE_HOURS = "generation_outside_hours"
REASON_DRAFTS_STUCK_DRAFTING = "drafts_stuck_drafting"
REASON_WORKER_STALE = "worker_stale"

OPENROUTER_ERROR_CODES = frozenset(
    {
        REASON_OPENROUTER_KEYS_EXHAUSTED,
        REASON_OPENROUTER_RATE_LIMITED,
        REASON_OPENROUTER_PAYMENT_REQUIRED,
        REASON_OPENROUTER_AUTH_FAILED,
        REASON_OPENROUTER_NO_KEYS,
    }
)

_REASON_PREFIX = "[reason="


def format_integration_error(code: str, message: str) -> str:
    """Embed machine-readable reason in gRPC/HTTP error text (rewrite → worker)."""
    return f"{_REASON_PREFIX}{code}] {message}"


def parse_integration_error_detail(message: str) -> tuple[str | None, str]:
    """Extract [reason=code] from the start or embedded in gRPC wrappers."""
    if not message:
        return None, ""
    if message.startswith(_REASON_PREFIX):
        start = 0
    else:
        # Worker stores grpc:StatusCode.…:[reason=code] …
        start = message.find(_REASON_PREFIX)
        if start < 0:
            return None, message
    code_start = start + len(_REASON_PREFIX)
    try:
        end = message.index("]", code_start)
    except ValueError:
        return None, message
    code = message[code_start:end]
    rest = message[end + 1 :].lstrip()
    return code or None, rest or message


def resolve_integration_error_code(message: str) -> str:
    """Prefer explicit [reason=code] from rewrite; else classify free text."""
    code, body = parse_integration_error_detail(message)
    if code:
        return code
    return classify_openrouter_message(body or message)


def is_body_too_short_message(message: str) -> bool:
    """True when LLM output failed the body length hard floor."""
    lower = (message or "").lower()
    return "must be at least" in lower and (
        "body_en" in lower or "body_ru" in lower or "body_" in lower
    )


_BODY_LEN_RE = re.compile(
    r"(body_ru|body_en)\s+must be at least\s+(\d+)\s+chars\s+\(got\s+(\d+)\)",
    re.IGNORECASE,
)

# Keep the concrete pydantic / schema reason under the Russian Queue banner.
_VALIDATION_DETAIL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"must not contain CJK|CJK characters", re.I),
        "в русском тексте иероглифы/CJK",
    ),
    (
        re.compile(r"only « » quotation|quotation marks", re.I),
        "кавычки не « »",
    ),
    (
        re.compile(
            r"(title_ru|title_en)\s+must be at least\s+(\d+)",
            re.I,
        ),
        "слишком короткий заголовок",
    ),
    (
        re.compile(r"quality gate failed:\s*(.+)", re.I),
        "quality gate",
    ),
    (
        re.compile(
            r"(body_ru|body_en)\s+must be at least\s+(\d+)\s+chars\s+\(got\s+(\d+)\)",
            re.I,
        ),
        "короткий body",
    ),
)


def _validation_detail_ru(message: str) -> str:
    """Short RU hint extracted from pydantic / gate text for the Queue."""
    text = message or ""
    lower = text.lower()
    for pattern, label in _VALIDATION_DETAIL_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        if label == "короткий body":
            return f"{match.group(1)}: {match.group(3)} < {match.group(2)}"
        if label == "слишком короткий заголовок":
            return f"{match.group(1)} < {match.group(2)} символов"
        if label == "quality gate":
            issues = (match.group(1) or "").strip()
            return f"quality gate: {issues[:160]}" if issues else label
        return label
    # Pydantic often ends with "Value error, …"
    ve = re.search(r"Value error,\s*(.+?)(?:\s+\[type=|$)", text, re.I | re.S)
    if ve:
        return ve.group(1).strip()[:160]
    if "validation error" in lower:
        # Last non-empty line is usually the field error.
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for ln in reversed(lines):
            if ln.lower().startswith(("for further", "errors", "input")):
                continue
            if "[reason=" in ln or ln.startswith("grpc:"):
                continue
            if len(ln) > 12:
                return ln[:160]
    return ""


def theme_editor_error_message(message: str, *, reason_code: str | None = None) -> str:
    """Human copy for Unum Queue under a failed theme card.

    Idempotent: already-human Russian hints are returned unchanged so list/webhook
    can safely re-run this on stored job.error — except when the banner is the
    old opaque validation line and the raw message still has a concrete detail.
    """
    text = (message or "").strip()
    if text.startswith("Короткий текст"):
        return text[:500]
    if text.startswith("В источниках слишком мало текста"):
        return text[:500]
    # Opaque banner without parentheses → try to recover detail from raw tail.
    if text.startswith("Черновик не прошёл валидацию") and "(" in text:
        return text[:500]
    thin = re.match(r"^theme_sources_too_thin:(\d+)<(\d+)\s*$", text)
    if thin:
        got, need = thin.group(1), thin.group(2)
        return (
            f"В источниках слишком мало текста ({got} < {need}). "
            "Нужна оригинальная статья хотя бы ~1000 символов — "
            "из заголовка/тизера черновик не пишем. Уберите тему."
        )[:500]
    if text in {"theme_source_withheld", "theme_source_incomplete"} or text.startswith(
        "theme_source_"
    ):
        if "withheld" in text:
            return (
                "Источник за paywall / без полного текста. "
                "Из lede черновик не пишем — уберите тему."
            )[:500]
        return (
            "Источник похож на обрезок (continue reading / подписка). "
            "Полную статью не получили — уберите тему."
        )[:500]
    code = reason_code or resolve_integration_error_code(text)
    if code == REASON_REWRITE_BODY_TOO_SHORT or is_body_too_short_message(text):
        match = _BODY_LEN_RE.search(text)
        if match:
            field, need, got = match.group(1), match.group(2), match.group(3)
            detail = f" ({field}: {got} < {need})"
        else:
            detail = ""
            lower = text.lower()
            for field in ("body_ru", "body_en"):
                if field in lower:
                    detail = f" ({field})"
                    break
        return (
            f"Короткий текст{detail} — черновик не принят. "
            "Перегенерируйте вручную или пропустите тему."
        )
    if code == REASON_REWRITE_VALIDATION_FAILED or text.startswith(
        "Черновик не прошёл валидацию"
    ):
        detail = _validation_detail_ru(text)
        if detail:
            return (
                f"Черновик не прошёл валидацию ({detail}). "
                "Перегенерируйте вручную или пропустите тему."
            )[:500]
        return (
            "Черновик не прошёл валидацию. "
            "Перегенерируйте вручную или пропустите тему."
        )
    _, rest = parse_integration_error_detail(text)
    # Never leak raw gRPC dumps into the editor Queue.
    if rest.startswith("grpc:") or "StatusCode." in rest:
        # Still try to surface a nested validation detail if present.
        detail = _validation_detail_ru(rest)
        if detail:
            return (
                f"Ошибка генерации ({detail}). "
                "Перегенерируйте вручную или пропустите тему."
            )[:500]
        return "Ошибка генерации. Перегенерируйте вручную или пропустите тему."
    return (rest or text or "Ошибка генерации.")[:500]


def resolve_theme_job_reason(error: str | None) -> str | None:
    """Recover reason_code from stored theme job error (human or tagged)."""
    if not error:
        return None
    code, _ = parse_integration_error_detail(error)
    if code:
        return code
    if error.startswith("Короткий текст"):
        return REASON_REWRITE_BODY_TOO_SHORT
    if error.startswith("Черновик не прошёл валидацию"):
        return REASON_REWRITE_VALIDATION_FAILED
    return resolve_integration_error_code(error)


def classify_openrouter_message(message: str) -> str:
    """Map OpenRouter / gRPC error text to an integration reason_code."""
    lower = message.lower()
    if is_body_too_short_message(lower):
        return REASON_REWRITE_BODY_TOO_SHORT
    if any(
        token in lower
        for token in (
            "validation error",
            "rewritecluster failed after",
            "enrichcluster failed after",
            "body_en must",
            "body_ru must",
            "value error",
        )
    ):
        return REASON_REWRITE_VALIDATION_FAILED
    if "no openrouter keys" in lower or "openrouter_key" in lower:
        return REASON_OPENROUTER_NO_KEYS
    if "402" in lower or any(
        token in lower
        for token in (
            "insufficient credit",
            "insufficient balance",
            "payment required",
            "billing",
            "purchase credits",
        )
    ):
        return REASON_OPENROUTER_PAYMENT_REQUIRED
    if "rate limit" in lower or "429" in lower:
        return REASON_OPENROUTER_RATE_LIMITED
    if any(token in lower for token in ("invalid api key", "unauthorized", "401", "403")):
        return REASON_OPENROUTER_AUTH_FAILED
    if "all openrouter keys exhausted" in lower or "keys exhausted" in lower:
        return REASON_OPENROUTER_KEYS_EXHAUSTED
    if any(token in lower for token in ("timeout", "timed out", "connect", "502", "503", "504")):
        return REASON_OPENROUTER_KEYS_EXHAUSTED
    # Unknown dispatch/LLM text — degraded, not "keys exhausted" (that false
    # positive hid body-length ValidationError as keys_exhausted in prod).
    return REASON_PIPELINE_DEGRADED


def human_reason_message(reason_code: str, *, detail: str | None = None) -> str:
    messages = {
        REASON_OK: "Пайплайн работает штатно.",
        REASON_QUEUE_EMPTY: "Нет новых unconsumed черновиков — это норма.",
        REASON_PIPELINE_DEGRADED: "Есть сырьё в очереди, но черновики не создаются.",
        REASON_REWRITE_VALIDATION_FAILED: (
            "LLM вернул черновик, который не прошёл валидацию "
            f"(длина body ≥{BODY_MIN_CHARS} символов, формат). "
            "Авто-retry отключён — перегенерируйте вручную или пропустите."
        ),
        REASON_REWRITE_BODY_TOO_SHORT: (
            f"Короткий текст (ниже hard-min {BODY_MIN_CHARS}). "
            "Авто-дожим длины отключён — перегенерируйте вручную или пропустите."
        ),
        REASON_OPENROUTER_KEYS_EXHAUSTED: (
            "Все LLM-слоты исчерпаны — проверьте OPENROUTER_KEY_1..3, "
            "ANTHROPIC_API_KEY, OPENAI_API_KEY и QWEN_API_KEY на rewrite."
        ),
        REASON_OPENROUTER_RATE_LIMITED: (
            "OpenRouter: rate limit free-tier — подождите или добавьте ключ."
        ),
        REASON_OPENROUTER_PAYMENT_REQUIRED: (
            "OpenRouter: закончились credits — пополните баланс или проверьте ключи "
            "(есть фолбэк Anthropic/OpenAI/Qwen, если заданы)."
        ),
        REASON_OPENROUTER_AUTH_FAILED: (
            "LLM auth failed — проверьте OPENROUTER_KEY_* / ANTHROPIC / OPENAI / QWEN."
        ),
        REASON_OPENROUTER_NO_KEYS: (
            "LLM-ключи не заданы в env сервиса rewrite "
            "(OPENROUTER_KEY_1..3 / ANTHROPIC_API_KEY / OPENAI_API_KEY / QWEN_API_KEY)."
        ),
        REASON_DISPATCH_DISABLED: "Dispatch выключен в Admin Settings (pipeline.dispatch_enabled).",
        REASON_INGESTION_DISABLED: "Ingestion выключен (pipeline.poll_enabled).",
        REASON_REWRITE_UNAVAILABLE: "scribely-rewrite недоступен по gRPC.",
        REASON_GENERATION_OUTSIDE_HOURS: (
            "Генерация статей вне рабочего окна (по умолчанию будни "
            "08:00–17:00 Europe/Minsk будни; выходные — ручной режим). Это штатно — без alert."
        ),
        REASON_DRAFTS_STUCK_DRAFTING: (
            "Черновики зависли в drafting и не доходят до Export "
            "(/drafts/today). Обычно worker OOM на poll/compliance — "
            "нужен рестарт worker и проверка логов."
        ),
        REASON_WORKER_STALE: (
            "Worker не пишет heartbeat — сервис упал или завис. "
            "Проверьте Railway service worker (Crashed/Killed)."
        ),
    }
    base = messages.get(reason_code, "Пайплайн scribely: см. detail.")
    if detail:
        return f"{base} ({detail})"
    return base
