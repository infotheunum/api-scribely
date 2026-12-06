from __future__ import annotations

import json

import pytest
from common.rewrite_body_limits import (
    BODY_MIN_CHARS,
    BODY_SOFT_MAX_CHARS,
    BODY_TARGET_MAX,
    BODY_TARGET_MIN,
    SPARSE_BODY_MIN_CHARS,
    SPARSE_TARGET_MAX,
    SPARSE_TARGET_MIN,
)
from common.rewrite_output_locales import set_output_locales
from common.token_usage import TokenUsage
from db.enums import PromptVersionStatus
from db.models import PromptVersion
from rewrite_app.rewrite.orchestrator import (
    CRITICAL_FACTS_BLOCK_KEY,
    _body_length_profile,
    _quality_required_facts,
    rewrite_cluster,
    source_looks_incomplete,
)
from rewrite_app.settings import RewriteSettings

_USAGE = TokenUsage(9, 8, 17)

# Covers the strictest source-proportional floor and the three-paragraph
# contract; individual tests still provide intentionally short bodies.
VALID_BODY_EN = "\n\n".join(["x" * 600] * 3)
VALID_BODY_RU = "\n\n".join(["y" * 600] * 3)

VALID_RESULT = {
    "title_en": "Bitcoin Surges Past $120,000 as ETF Inflows Accelerate",
    "body_en": VALID_BODY_EN,
    "title_ru": "Биткоин превысил $120,000 на фоне роста притоков в ETF",
    "body_ru": VALID_BODY_RU,
    "title_en_variants": [],
    "title_ru_variants": [],
    "sponsor_flag": False,
    "press_release_flag": False,
    "disclaimer_flag": True,
    "suggested_category_slug": "cryptocurrency",
    "tags": [{"slug": "etf", "name": "ETF"}],
    "seo_en": {
        "seo_title": "t",
        "seo_description": "d",
        "slug": "s",
        "og_title": "o",
        "og_description": "od",
        "focus_keyphrase": "bitcoin etf",
        "keywords": ["bitcoin"],
    },
    "seo_ru": {
        "seo_title": "t",
        "seo_description": "d",
        "slug": "s",
        "og_title": "o",
        "og_description": "od",
        "focus_keyphrase": "биткоин etf",
        "keywords": ["биткоин"],
    },
    "image_brief": {
        "image_brief": "b",
        "image_mood": "neutral",
        "image_subjects": ["bitcoin"],
        "image_style": "photo",
        "image_do_not": [],
        "image_alt": "a",
        "image_caption": "c",
        "image_source_suggestion": "s",
    },
}


@pytest.mark.parametrize(
    ("source_chars", "expected", "hard_min"),
    [
        # Sparse hard-min never exceeds usable source mass (no forced water).
        (200, (SPARSE_TARGET_MIN, SPARSE_TARGET_MAX), 200),
        (400, (SPARSE_TARGET_MIN, SPARSE_TARGET_MAX), 400),
        (799, (SPARSE_TARGET_MIN, SPARSE_TARGET_MAX), SPARSE_BODY_MIN_CHARS),
        (999, (SPARSE_TARGET_MIN, SPARSE_TARGET_MAX), SPARSE_BODY_MIN_CHARS),
        (1000, (BODY_TARGET_MIN, BODY_TARGET_MAX), BODY_MIN_CHARS),
        (2200, (BODY_TARGET_MIN, BODY_TARGET_MAX), BODY_MIN_CHARS),
        (3000, (BODY_TARGET_MIN, BODY_TARGET_MAX), BODY_MIN_CHARS),
        (5000, (BODY_TARGET_MIN, BODY_TARGET_MAX), BODY_MIN_CHARS),
        (5001, (BODY_TARGET_MIN, BODY_SOFT_MAX_CHARS), BODY_MIN_CHARS),
    ],
)
def test_body_length_profile_scales_with_source_volume(source_chars, expected, hard_min):
    profile = _body_length_profile("x" * source_chars)

    assert (profile.target_min, profile.target_max) == expected
    assert profile.hard_min == hard_min
    assert profile.source_chars == source_chars


def test_empty_body_is_unrewritable():
    from common.rewrite_body_limits import (
        THEME_MIN_SOURCE_CHARS,
        is_unrewritable_source_body,
    )

    assert is_unrewritable_source_body(0) is True
    assert is_unrewritable_source_body(80) is True
    assert is_unrewritable_source_body(999) is True
    assert is_unrewritable_source_body(THEME_MIN_SOURCE_CHARS) is False
    assert is_unrewritable_source_body(280) is True  # old sparse floor; no longer rewriteable

def test_body_length_profile_incomplete_flag_forces_sparse_even_on_long_text():
    profile = _body_length_profile("x" * 3000, incomplete=True)
    assert profile.hard_min == SPARSE_BODY_MIN_CHARS
    assert (profile.target_min, profile.target_max) == (
        SPARSE_TARGET_MIN,
        SPARSE_TARGET_MAX,
    )


def test_body_length_profile_uses_excerpt_mass_not_wrapped_metadata():
    """Theme sources_text includes titles/URLs — floor must follow body mass."""
    wrapped = (
        "[Bitcoin sinkt] (Handelsblatt, de, tier 1, https://example.com/a)\n"
        + ("body" * 150)
        + "\n\n[Nikkei fällt] (Nikkei, ja, tier 1, https://example.com/b)\n"
        + ("body" * 150)
    )
    assert len(wrapped) > 1000
    excerpt_only = 800
    profile = _body_length_profile(wrapped, source_body_chars=excerpt_only)
    assert profile.source_chars == excerpt_only
    assert profile.hard_min < BODY_MIN_CHARS
    assert profile.hard_min == SPARSE_BODY_MIN_CHARS


@pytest.mark.parametrize(
    "text",
    [
        "Headline only " + "x" * 50,
        "Intro teaser. Read the full story on our site.",
        "Краткий лид. Читать далее на сайте издания.",
    ],
)
def test_source_looks_incomplete(text):
    assert source_looks_incomplete(text) is True


def test_source_looks_complete_for_full_article():
    assert source_looks_incomplete("x" * 2000) is False


def test_quality_required_facts_keeps_critical_kinds_within_review_budget():
    facts = "\n".join(
        [
            "- [number] 100 долларов",
            "- [what] Компания открыла рынок",
            "- [quote] Цитата руководителя",
            "- [number] 200 долларов",
            "- [essence] Компания открыла новый рынок для клиентов",
            "- [when] 14 сентября",
            "- [who] Руководитель компании",
            "- [number] 300 долларов",
            "- [number] 400 долларов",
            "- [number] 500 долларов",
            "- [number] 600 долларов",
            "- [number] 700 долларов",
            "- [number] 800 долларов",
        ]
    )

    selected = _quality_required_facts(facts).splitlines()

    assert len(selected) <= 12
    assert selected[0] == "- [essence] Компания открыла новый рынок для клиентов"
    assert "- [number] 100 долларов" in selected
    assert "- [when] 14 сентября" in selected
    assert "- [what] Компания открыла рынок" in selected
    assert "- [quote] Цитата руководителя" in selected
    number_rows = [line for line in selected if line.lstrip().startswith("- [number]")]
    assert len(number_rows) <= 3


def test_quality_required_facts_caps_numbers_on_short_registry():
    facts = "\n".join(
        [
            "- [essence] Event",
            "- [who] Alice",
            "- [number] $1",
            "- [number] $2",
            "- [number] $3",
            "- [number] $4",
            "- [number] $5",
        ]
    )
    selected = _quality_required_facts(facts).splitlines()
    number_rows = [line for line in selected if line.lstrip().startswith("- [number]")]
    assert len(number_rows) == 3
    assert "- [essence] Event" in selected
    assert "- [who] Alice" in selected


def test_rewrite_cluster_includes_source_proportional_target(
    clean_db, prompt_version, monkeypatch
):
    seen: dict = {}
    _disable_critical_facts_block(clean_db)

    def _fake(*_args, **kwargs):
        seen.update(kwargs)
        return json.dumps(VALID_RESULT), "openai", "gpt-4o-mini", _USAGE

    monkeypatch.setattr("rewrite_app.rewrite.orchestrator.call_with_rotation", _fake)
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block", lambda db: ""
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )

    rewrite_cluster(
        clean_db,
        RewriteSettings(),
        prompt_version,
        sources_text="x" * 3000,
        facts_text="facts",
        flags_text="flags",
    )

    assert f"цель {BODY_TARGET_MIN}–{BODY_TARGET_MAX}" in seen["system_prompt"]
    assert "hard-min 1500" in seen["system_prompt"]
    assert "около 3000 символов" in seen["system_prompt"]  # source length hint
    assert "НЕОТМЕНИМАЯ ПРОВЕРКА ВЕРНОСТИ" in seen["system_prompt"]
    assert "ПУНКТУАЦИЯ" in seen["system_prompt"]
    assert "Никогда не приписывай дате отсутствующий в оригинале год" in seen["system_prompt"]
    assert "биткоин» и «эфир" in seen["system_prompt"]
    assert "«2 000»,\n  «10 000»" in seen["system_prompt"]
    assert f"цель {BODY_TARGET_MIN}-{BODY_TARGET_MAX}" in seen["user_prompt"]


@pytest.fixture
def prompt_version(clean_db) -> PromptVersion:
    version = PromptVersion(template="system prompt", status=PromptVersionStatus.ACTIVE)
    clean_db.add(version)
    clean_db.commit()
    clean_db.refresh(version)
    return version


def _enable_both_locales(clean_db) -> None:
    set_output_locales(clean_db, ["en", "ru"])
    clean_db.commit()


def _disable_critical_facts_block(clean_db) -> None:
    """Happy-path fixtures use VALID_RESULT which is not fact-aligned."""
    from db.app_settings import set_setting

    set_setting(clean_db, CRITICAL_FACTS_BLOCK_KEY, False)
    clean_db.commit()


def test_rewrite_cluster_advisory_review_without_hard_gate(
    clean_db, prompt_version, monkeypatch
):
    """Both gates off: attach filters/summary, never dead-letter."""
    from db.app_settings import set_setting

    _enable_both_locales(clean_db)
    set_setting(clean_db, "quality_gate.enabled", False)
    set_setting(clean_db, CRITICAL_FACTS_BLOCK_KEY, False)
    clean_db.commit()

    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.call_with_rotation",
        lambda *a, **kw: (json.dumps(VALID_RESULT), "openai", "gpt-4o-mini", _USAGE),
    )
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )

    _result, _key, _model, _usage, report = rewrite_cluster(
        clean_db,
        RewriteSettings(),
        prompt_version,
        sources_text=(
            "Fund bought 950 BTC at $79 670. CEO Jane Smith said the deal closed."
            + (" context." * 200)
        ),
        facts_text="- [number] $79 670\n- [number] 950 BTC\n- [who] Jane Smith",
        flags_text="flags",
    )

    assert report.get("quality_gate_mode") == "advisory"
    assert report.get("source_incomplete") is False
    assert "summary" in report
    assert "filters" in report
    # Missing money figure is critical in filters but must not raise in advisory.
    assert report["summary"]["verdict"] in {"blocked", "needs_attention", "publishable"}


def test_rewrite_cluster_critical_facts_block_rejects_missing_numbers(
    clean_db, prompt_version, monkeypatch
):
    """Default critical_facts_block: filters 1–5 critical → regenerate/fail."""
    from db.app_settings import set_setting

    _enable_both_locales(clean_db)
    set_setting(clean_db, "quality_gate.enabled", False)
    # Leave critical_facts_block at default True (or set explicitly).
    set_setting(clean_db, CRITICAL_FACTS_BLOCK_KEY, True)
    clean_db.commit()

    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.call_with_rotation",
        lambda *a, **kw: (json.dumps(VALID_RESULT), "openai", "gpt-4o-mini", _USAGE),
    )
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )

    with pytest.raises(RuntimeError, match="failed after"):
        rewrite_cluster(
            clean_db,
            RewriteSettings(),
            prompt_version,
            sources_text=(
                "Fund bought 950 BTC at $79 670. CEO Jane Smith said the deal closed."
                + (" context." * 200)
            ),
            facts_text="- [number] $79 670\n- [number] 950 BTC\n- [who] Jane Smith",
            flags_text="flags",
        )


def test_rewrite_cluster_sparse_source_uses_reduced_target(
    clean_db, prompt_version, monkeypatch
):
    seen: dict = {}

    def _fake(*_args, **kwargs):
        seen.update(kwargs)
        return json.dumps(VALID_RESULT), "openai", "gpt-4o-mini", _USAGE

    monkeypatch.setattr("rewrite_app.rewrite.orchestrator.call_with_rotation", _fake)
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block", lambda db: ""
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )
    from db.app_settings import set_setting

    _enable_both_locales(clean_db)
    set_setting(clean_db, CRITICAL_FACTS_BLOCK_KEY, False)
    clean_db.commit()

    _result, *_rest, report = rewrite_cluster(
        clean_db,
        RewriteSettings(),
        prompt_version,
        sources_text="BlackRock ETF. Read the full story.",
        facts_text="- [who] BlackRock",
        flags_text="flags",
    )

    assert f"цель {SPARSE_TARGET_MIN}–{SPARSE_TARGET_MAX}" in seen["system_prompt"]
    assert f"hard-min {SPARSE_BODY_MIN_CHARS}" in seen["system_prompt"]
    assert report.get("source_incomplete") is True
    assert "source_incomplete=true" in seen["user_prompt"]


def test_rewrite_cluster_parses_valid_response(clean_db, prompt_version, monkeypatch):
    _enable_both_locales(clean_db)
    _disable_critical_facts_block(clean_db)
    seen: dict = {}

    def _fake(*a, **kw):
        seen.update(kw)
        return (json.dumps(VALID_RESULT), "openai", "gpt-4o-mini", _USAGE)

    monkeypatch.setattr("rewrite_app.rewrite.orchestrator.call_with_rotation", _fake)
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )

    result, key_alias, model, usage, _review_report = rewrite_cluster(
        clean_db,
        RewriteSettings(),
        prompt_version,
        sources_text="s",
        facts_text="f",
        flags_text="fl",
        prefer_key_alias="openai",
    )

    assert result.title_en == VALID_RESULT["title_en"]
    assert result.disclaimer_flag is True
    assert len(result.tags) == 1
    assert key_alias == "openai"
    assert model == "gpt-4o-mini"
    assert usage.total_tokens == 17
    assert seen.get("prefer_key_alias") == "openai"
    assert seen.get("advance") is False


def test_rewrite_cluster_ru_only_clears_en(clean_db, prompt_version, monkeypatch):
    set_output_locales(clean_db, ["ru"])
    clean_db.commit()
    _disable_critical_facts_block(clean_db)
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.call_with_rotation",
        lambda *a, **kw: (json.dumps(VALID_RESULT), "key_1", "openai/gpt-oss-20b:free", _USAGE),
    )
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )

    result, *_ = rewrite_cluster(
        clean_db,
        RewriteSettings(),
        prompt_version,
        sources_text="s",
        facts_text="f",
        flags_text="fl",
    )
    assert result.title_en == ""
    assert result.body_en == ""
    assert result.title_ru == VALID_RESULT["title_ru"]


def test_rewrite_cluster_accepts_body_over_soft_max(clean_db, prompt_version, monkeypatch):
    """Bodies longer than soft aspiration (~3000) must not be regenerated."""
    _enable_both_locales(clean_db)
    _disable_critical_facts_block(clean_db)
    long_ok = dict(VALID_RESULT, body_en="x" * (BODY_SOFT_MAX_CHARS + 500))
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.call_with_rotation",
        lambda *a, **kw: (json.dumps(long_ok), "openai", "gpt-4o-mini", _USAGE),
    )
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )
    result, *_ = rewrite_cluster(
        clean_db,
        RewriteSettings(anthropic_api_key="editor-key"),
        prompt_version,
        sources_text="s",
        facts_text="f",
        flags_text="fl",
    )
    assert len(result.body_en) > BODY_SOFT_MAX_CHARS


def test_rewrite_cluster_rejects_too_short_body(clean_db, prompt_version, monkeypatch):
    _enable_both_locales(clean_db)
    _disable_critical_facts_block(clean_db)
    bad = dict(VALID_RESULT, body_en="too short")
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.call_with_rotation",
        lambda *a, **kw: (json.dumps(bad), "key_1", "m", _USAGE),
    )
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block",
        lambda db: "",
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug",
        lambda slug, **kw: slug or "world",
    )
    with pytest.raises(RuntimeError, match="failed after"):
        rewrite_cluster(
            clean_db,
            RewriteSettings(),
            prompt_version,
            sources_text="s",
            facts_text="f",
            flags_text="fl",
        )


def test_rewrite_cluster_one_shot_no_auto_retry_on_short_body(
    clean_db, prompt_version, monkeypatch
):
    """Short body / validation: exactly one LLM call, then Queue for manual regen."""
    from common.llm_providers import set_enabled_providers

    _enable_both_locales(clean_db)
    _disable_critical_facts_block(clean_db)
    set_enabled_providers(clean_db, ["openai", "anthropic"])
    clean_db.commit()
    short = dict(
        VALID_RESULT,
        body_ru="Короткий подтвержденный текст.\n\nВторой абзац.\n\nТретий абзац.",
    )
    calls: list[dict] = []

    def _fake(*_args, **kwargs):
        calls.append(kwargs)
        return json.dumps(short), "openai", "gpt-4o-mini", _USAGE

    monkeypatch.setattr("rewrite_app.rewrite.orchestrator.call_with_rotation", _fake)
    monkeypatch.setattr(
        "rewrite_app.rewrite.orchestrator.site_category_prompt_block", lambda db: ""
    )
    monkeypatch.setattr(
        "common.site_categories.resolve_site_category_slug", lambda slug, **kw: slug or "world"
    )

    with pytest.raises(RuntimeError, match="failed after 1 attempts"):
        rewrite_cluster(
            clean_db,
            RewriteSettings(anthropic_api_key="editor-key"),
            prompt_version,
            sources_text="source facts",
            facts_text="facts",
            flags_text="flags",
        )

    assert len(calls) == 1
