from __future__ import annotations

import pytest
from common.manual_llm_catalog import (
    DEFAULT_MANUAL_MODEL_ID,
    catalog_payload,
    resolve_manual_model,
    resolve_reasoning_effort,
)


def test_catalog_default_41_mini_without_4o_mini() -> None:
    payload = catalog_payload()
    ids = {item["id"] for item in payload["items"]}
    assert DEFAULT_MANUAL_MODEL_ID == "gpt-4.1-mini"
    assert payload["default_model"] == "gpt-4.1-mini"
    assert "gpt-4o-mini" not in ids
    assert ids == {
        "gpt-4.1-mini",
        "gpt-5-mini",
        "gpt-5",
        "gpt-5.2",
    }
    for item in payload["items"]:
        assert item["provider"] == "openai"
        assert "approx_usd_per_article" not in item


def test_legacy_4o_mini_maps_to_default() -> None:
    model = resolve_manual_model("gpt-4o-mini")
    assert model.id == "gpt-4.1-mini"


def test_resolve_reasoning_only_for_gpt5() -> None:
    gpt41 = resolve_manual_model("gpt-4.1-mini")
    assert resolve_reasoning_effort(gpt41, "high") is None
    gpt5 = resolve_manual_model("gpt-5")
    assert resolve_reasoning_effort(gpt5, None) == "low"
    assert resolve_reasoning_effort(gpt5, "medium") == "medium"
    with pytest.raises(ValueError):
        resolve_reasoning_effort(gpt5, "ultra")


def test_unknown_model_rejected() -> None:
    with pytest.raises(ValueError):
        resolve_manual_model("gpt-5-pro")
    with pytest.raises(ValueError):
        resolve_manual_model("claude-sonnet-4-5-20250929")
    with pytest.raises(ValueError):
        resolve_manual_model("qwen-plus")
