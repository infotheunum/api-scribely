"""Allowlist of LLM models for manual theme-rewrite (Актуальная тема)."""

from __future__ import annotations

from dataclasses import dataclass

# GPT-5 family supports reasoning_effort on Chat Completions.
REASONING_EFFORTS = ("minimal", "low", "medium", "high")

# Retired from the picker; map enqueue to current default (no 422).
_LEGACY_MODEL_IDS = frozenset({"gpt-4o-mini"})


@dataclass(frozen=True)
class ManualLlmModel:
    id: str
    provider: str  # openai
    label: str
    supports_reasoning_effort: bool
    tier: str  # cheap | mid | high


# Manual theme-rewrite: OpenAI only. Default = gpt-4.1-mini.
MANUAL_LLM_MODELS: tuple[ManualLlmModel, ...] = (
    ManualLlmModel(
        id="gpt-4.1-mini",
        provider="openai",
        label="GPT-4.1 mini (default)",
        supports_reasoning_effort=False,
        tier="cheap",
    ),
    ManualLlmModel(
        id="gpt-5-mini",
        provider="openai",
        label="GPT-5 mini",
        supports_reasoning_effort=True,
        tier="cheap",
    ),
    ManualLlmModel(
        id="gpt-5",
        provider="openai",
        label="GPT-5",
        supports_reasoning_effort=True,
        tier="mid",
    ),
    ManualLlmModel(
        id="gpt-5.2",
        provider="openai",
        label="GPT-5.2",
        supports_reasoning_effort=True,
        tier="mid",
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
    if mid in _LEGACY_MODEL_IDS:
        mid = DEFAULT_MANUAL_MODEL_ID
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
