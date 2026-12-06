from common.theme_result_preview import (
    RESULT_PREVIEW_METADATA_KEY,
    preview_from_grpc_trailing_metadata,
    preview_from_rewrite_payload,
)


def test_preview_from_rewrite_payload_keeps_public_fields_only():
    from common.theme_result_preview import attach_llm_usage_to_preview

    preview = preview_from_rewrite_payload(
        {
            "title_ru": " Заголовок ",
            "body_ru": "Текст",
            "suggested_category_slug": " cryptocurrency ",
            "seo_ru": {"slug": "x"},
            "tags": [{"slug": "a"}],
            "llm_prompt_tokens": 100,
            "llm_completion_tokens": 20,
            "llm_total_tokens": 120,
            "rewrite_llm_model": "gpt-4.1-mini-2025-04-14",
        }
    )
    assert preview == {
        "title_ru": "Заголовок",
        "body_ru": "Текст",
        "suggested_category_slug": "cryptocurrency",
        "llm_prompt_tokens": 100,
        "llm_completion_tokens": 20,
        "llm_total_tokens": 120,
        "rewrite_llm_model": "gpt-4.1-mini-2025-04-14",
    }
    merged = attach_llm_usage_to_preview(
        {"body_ru": "x"},
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        model="gpt-4.1-mini",
        key_alias="openai",
    )
    assert merged["llm_total_tokens"] == 15
    assert merged["rewrite_llm_key_alias"] == "openai"


def test_preview_from_grpc_trailing_metadata():
    payload = {
        "title_ru": "RU",
        "body_ru": "тело",
        "title_en": "EN",
        "body_en": "body",
    }
    raw = __import__("json").dumps(payload, ensure_ascii=False).encode("utf-8")
    preview = preview_from_grpc_trailing_metadata(
        ((RESULT_PREVIEW_METADATA_KEY, raw),)
    )
    assert preview == payload
