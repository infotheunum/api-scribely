from __future__ import annotations

from types import SimpleNamespace

from common.theme_accept import theme_job_can_accept, theme_preview_has_body


def test_theme_preview_has_body() -> None:
    assert theme_preview_has_body({"body_ru": "x"})
    assert theme_preview_has_body({"body_en": " y "})
    assert not theme_preview_has_body({"title_ru": "only title"})
    assert not theme_preview_has_body({})
    assert not theme_preview_has_body(None)


def test_preview_keeps_suggested_category_slug() -> None:
    from common.theme_result_preview import preview_from_rewrite_payload

    out = preview_from_rewrite_payload(
        {
            "title_ru": "T",
            "body_ru": "body",
            "suggested_category_slug": "cryptocurrency",
            "seo_ru": {"slug": "noise"},
        }
    )
    assert out["suggested_category_slug"] == "cryptocurrency"
    assert "seo_ru" not in out


def test_llm_usage_from_theme_preview() -> None:
    from common.theme_accept import llm_usage_from_theme_preview

    prompt, completion, total, model, key = llm_usage_from_theme_preview(
        {
            "llm_prompt_tokens": 11129,
            "llm_completion_tokens": 2051,
            "llm_total_tokens": 13180,
            "rewrite_llm_model": "gpt-4.1-mini-2025-04-14",
            "rewrite_llm_key_alias": "openai",
        },
        fallback_model="gpt-4.1-mini",
    )
    assert (prompt, completion, total) == (11129, 2051, 13180)
    assert model == "gpt-4.1-mini-2025-04-14"
    assert key == "openai"
    # Missing usage → zeros; model falls back to job.llm_model.
    prompt, completion, total, model, key = llm_usage_from_theme_preview(
        {"body_ru": "x"}, fallback_model="gpt-4.1-mini"
    )
    assert (prompt, completion, total, model, key) == (0, 0, 0, "gpt-4.1-mini", None)


def test_theme_job_can_accept_requires_body_not_cluster() -> None:
    base = dict(
        status="failed",
        error="body_ru must be at least 1500 chars (got 900)",
        draft_id=None,
        cluster_id=None,
        result_preview={"title_ru": "T", "body_ru": "short body"},
    )
    assert theme_job_can_accept(SimpleNamespace(**base)) is True
    assert theme_job_can_accept(SimpleNamespace(**{**base, "cluster_id": "c1"})) is True
    assert (
        theme_job_can_accept(SimpleNamespace(**{**base, "result_preview": {"title_ru": "T"}}))
        is False
    )
    assert theme_job_can_accept(SimpleNamespace(**{**base, "status": "done"})) is False
    assert (
        theme_job_can_accept(SimpleNamespace(**{**base, "error": "dismissed: editor_skip"}))
        is False
    )
