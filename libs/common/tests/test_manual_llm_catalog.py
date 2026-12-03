from __future__ import annotations

import pytest
from common.manual_llm_catalog import (
    DEFAULT_MANUAL_MODEL_ID,
    catalog_payload,
    resolve_manual_model,
    resolve_reasoning_effort,
)


def test_catalog_only_gpt_4o_mini() -> None:
    payload = catalog_payload()
    ids = {item["id"] for item in payload["items"]}
    assert DEFAULT_MANUAL_MODEL_ID == "gpt-4o-mini"
    assert ids == {"gpt-4o-mini"}
    for item in payload["items"]:
        assert item["provider"] == "openai"
        assert "approx_usd_per_article" not in item
        assert item["supports_reasoning_effort"] is False


def test_resolve_reasoning_disabled_for_default() -> None:
    mini = resolve_manual_model("gpt-4o-mini")
    assert resolve_reasoning_effort(mini, "high") is None
    assert resolve_reasoning_effort(mini, None) is None


def test_unknown_models_rejected() -> None:
    with pytest.raises(ValueError):
        resolve_manual_model("gpt-4.1-mini")
    with pytest.raises(ValueError):
        resolve_manual_model("gpt-5")
    with pytest.raises(ValueError):
        resolve_manual_model("claude-sonnet-4-5-20250929")
    with pytest.raises(ValueError):
        resolve_manual_model("qwen-plus")
