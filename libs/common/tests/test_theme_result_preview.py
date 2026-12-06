from common.theme_result_preview import (
    RESULT_PREVIEW_METADATA_KEY,
    preview_from_grpc_trailing_metadata,
    preview_from_rewrite_payload,
)


def test_preview_from_rewrite_payload_keeps_public_fields_only():
    preview = preview_from_rewrite_payload(
        {
            "title_ru": " Заголовок ",
            "body_ru": "Текст",
            "suggested_category_slug": " cryptocurrency ",
            "seo_ru": {"slug": "x"},
            "tags": [{"slug": "a"}],
        }
    )
    assert preview == {
        "title_ru": "Заголовок",
        "body_ru": "Текст",
        "suggested_category_slug": "cryptocurrency",
    }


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
