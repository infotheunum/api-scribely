from __future__ import annotations

import pytest

from common.manual_llm_catalog import (
    DEFAULT_MANUAL_MODEL_ID,
    catalog_payload,
    resolve_manual_model,
    resolve_reasoning_effort,
)


def test_catalog_has_default_and_sonnet_cap() -> None:
    payload = catalog_payload()
    ids = {item["id"] for item in payload["items"]}
    assert DEFAULT_MANUAL_MODEL_ID in ids
    assert "claude-sonnet-4-5-20250929" in ids
    assert "claude-opus" not in " ".join(ids)


def test_resolve_reasoning_only_for_gpt5() -> None:
    mini = resolve_manual_model("gpt-4.1-mini")
    assert resolve_reasoning_effort(mini, "high") is None
    gpt5 = resolve_manual_model("gpt-5")
    assert resolve_reasoning_effort(gpt5, None) == "low"
    assert resolve_reasoning_effort(gpt5, "medium") == "medium"
    with pytest.raises(ValueError):
        resolve_reasoning_effort(gpt5, "ultra")


def test_unknown_model_rejected() -> None:
    with pytest.raises(ValueError):
        resolve_manual_model("gpt-5-pro")
