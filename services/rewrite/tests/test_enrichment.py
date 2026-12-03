from __future__ import annotations

import pytest
from common.token_usage import TokenUsage
from rewrite_app.enrich.enrichment import enrich_cluster
from rewrite_app.rewrite.rotation import AllKeysExhaustedError
from rewrite_app.settings import RewriteSettings

_USAGE = TokenUsage(1, 2, 3)


def test_enrich_cluster_parses_valid_response(clean_db, monkeypatch):
    seen: dict = {}

    def _fake(*a, **kw):
        seen.update(kw)
        return (
            '{"facts": [{"kind": "who", "text": "SEC"}], "press_release": false, '
            '"regulated": true, "market_sensitive": false, "fact_conflict": false, '
            '"fact_conflict_note": ""}',
            "qwen",
            "qwen-plus",
            _USAGE,
        )

    monkeypatch.setattr("rewrite_app.enrich.enrichment.call_with_rotation", _fake)

    result, key_alias, model, usage = enrich_cluster(
        clean_db, RewriteSettings(), sources_text="some article text"
    )

    assert result.regulated is True
    assert len(result.facts) == 1
    assert key_alias == "qwen"
    assert usage.total_tokens == 3
    assert seen.get("advance") is True


def test_enrich_cluster_keeps_editorial_exclusion_flags(clean_db, monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.enrich.enrichment.call_with_rotation",
        lambda *a, **kw: (
            '{"facts": [], "press_release": false, "regulated": false, '
            '"market_sensitive": false, "fact_conflict": false, "fact_conflict_note": "", '
            '"political_core": true, "promotional_or_partner": false, '
            '"exclusion_evidence": "Материал посвящен выборам"}',
            "qwen",
            "qwen-plus",
            _USAGE,
        ),
    )
    result, *_ = enrich_cluster(clean_db, RewriteSettings(), sources_text="text")
    assert result.political_core is True
    assert result.exclusion_evidence == "Материал посвящен выборам"


def test_enrich_forces_promotional_from_compliance_prefix(clean_db, monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.enrich.enrichment.call_with_rotation",
        lambda *a, **kw: (
            '{"facts": [], "press_release": false, "regulated": false, '
            '"market_sensitive": false, "fact_conflict": false, "fact_conflict_note": "", '
            '"political_core": false, "promotional_or_partner": false, '
            '"exclusion_evidence": ""}',
            "qwen",
            "qwen-plus",
            _USAGE,
        ),
    )
    sources = (
        "[COMPLIANCE: sponsored_or_partner — «Sponsored»]\n\n"
        "Novee launched Infrastructure Pentesting for corporate networks."
    )
    result, *_ = enrich_cluster(clean_db, RewriteSettings(), sources_text=sources)
    assert result.promotional_or_partner is True
    assert "Sponsored" in result.exclusion_evidence


def test_enrich_clears_fact_conflict_without_note(clean_db, monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.enrich.enrichment.call_with_rotation",
        lambda *a, **kw: (
            '{"facts": [], "press_release": false, "regulated": false, '
            '"market_sensitive": false, "fact_conflict": true, "fact_conflict_note": "  ", '
            '"political_core": false, "promotional_or_partner": false, '
            '"exclusion_evidence": ""}',
            "openai",
            "gpt-4.1-mini",
            _USAGE,
        ),
    )
    result, *_ = enrich_cluster(clean_db, RewriteSettings(), sources_text="text")
    assert result.fact_conflict is False


def test_enrich_cluster_regenerates_on_invalid_json_then_succeeds(clean_db, monkeypatch):
    responses = iter(
        [
            ("not json at all", "key_1", "m", _USAGE),
            (
                '{"facts": [], "press_release": false, "regulated": false, '
                '"market_sensitive": false, "fact_conflict": false, "fact_conflict_note": ""}',
                "key_1",
                "m",
                _USAGE,
            ),
        ]
    )
    monkeypatch.setattr(
        "rewrite_app.enrich.enrichment.call_with_rotation", lambda *a, **kw: next(responses)
    )

    result, _, _, _ = enrich_cluster(clean_db, RewriteSettings(), sources_text="text")
    assert result.press_release is False


def test_enrich_cluster_raises_after_max_attempts_of_garbage(clean_db, monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.enrich.enrichment.call_with_rotation",
        lambda *a, **kw: ("not json", "key_1", "m", _USAGE),
    )
    with pytest.raises(RuntimeError, match="failed after"):
        enrich_cluster(clean_db, RewriteSettings(), sources_text="text")


def test_enrich_cluster_propagates_all_keys_exhausted(clean_db, monkeypatch):
    def _raise(*a, **kw):
        raise AllKeysExhaustedError("nope")

    monkeypatch.setattr("rewrite_app.enrich.enrichment.call_with_rotation", _raise)
    with pytest.raises(AllKeysExhaustedError):
        enrich_cluster(clean_db, RewriteSettings(), sources_text="text")
