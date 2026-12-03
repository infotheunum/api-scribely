"""Allowlist of LLM models for manual theme-rewrite (Актуальная тема)."""

from __future__ import annotations

from dataclasses import dataclass

# Kept for API compat if a future model supports reasoning_effort again.
REASONING_EFFORTS = ("minimal", "low", "medium", "high")


@dataclass(frozen=True)
class ManualLlmModel:
    id: str
    provider: str  # openai
    label: str
    supports_reasoning_effort: bool
    tier: str  # cheap | mid | high


# Manual theme-rewrite: только GPT-4.1 mini (стабильно / дешево). GPT-5 убраны —
# ломали вызовы (max_tokens) и не нужны в редакторском контуре.
MANUAL_LLM_MODELS: tuple[ManualLlmModel, ...] = (
    ManualLlmModel(
        id="gpt-4.1-mini",
        provider="openai",
        label="GPT-4.1 mini (default)",
        supports_reasoning_effort=False,
        tier="cheap",
    ),
)

DEFAULT_MANUAL_MODEL_ID = "gpt-4.1-mini"
_BY_ID = {m.id: m for m in MANUAL_LLM_MODELS}


def catalog_payload() -> dict:
    return {
        "default_model": DEFAULT_MANUAL_MODEL_ID,
        "reasoning_efforts": list(REASONING_EFFORTS),
        "default_reasoning_effort": "low",
        "items": [
            {
                "id": m.id,
                "provider": m.provider,
                "label": m.label,
                "supports_reasoning_effort": m.supports_reasoning_effort,
                "tier": m.tier,
            }
            for m in MANUAL_LLM_MODELS
        ],
    }


def resolve_manual_model(model_id: str | None) -> ManualLlmModel:
    mid = (model_id or "").strip() or DEFAULT_MANUAL_MODEL_ID
    model = _BY_ID.get(mid)
    if model is None:
        raise ValueError(f"unsupported_manual_model:{mid}")
    return model


def resolve_reasoning_effort(
    model: ManualLlmModel, effort: str | None
) -> str | None:
    raw = (effort or "").strip().lower()
    if not model.supports_reasoning_effort:
        return None
    if not raw:
        return "low"
    if raw not in REASONING_EFFORTS:
        raise ValueError(f"unsupported_reasoning_effort:{raw}")
    return raw
