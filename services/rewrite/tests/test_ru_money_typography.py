from __future__ import annotations

from common.ru_money_typography import normalize_ru_money_typography
from rewrite_app.rewrite.schemas import RewriteResultSchema


def test_normalize_western_thousands_and_decimals():
    assert normalize_ru_money_typography("цена $1,600") == "цена $1 600"
    assert normalize_ru_money_typography("объём $8,379.67") == "объём $8 379,67"
    assert normalize_ru_money_typography("диапазон $64,000-$66,000") == (
        "диапазон $64 000-$66 000"
    )


def test_normalize_full_million_words():
    assert "млн" in normalize_ru_money_typography("около 2 миллионов долларов")
    assert "млрд" in normalize_ru_money_typography("почти 3 миллиардов долларов")


def test_schema_applies_ru_money_typography():
    ru_body = (
        "Лид с суммой $1,600.\n\n"
        + ("Второй абзац про рынок и спрос. " * 50)
        + "\n\n"
        + ("Третий абзац с выводом по цифрам. " * 50)
    )
    en_body = (
        "Lead with context.\n\n"
        + ("Middle paragraph about markets. " * 50)
        + "\n\n"
        + ("Closing paragraph with summary. " * 50)
    )
    payload = {
        "title_en": "Bitcoin Surges Past $120,000 as ETF Inflows Accelerate",
        "body_en": en_body,
        "title_ru": "Биткоин вырос на фоне $1,600",
        "body_ru": ru_body,
        "title_en_variants": [],
        "title_ru_variants": [],
        "sponsor_flag": False,
        "press_release_flag": False,
        "disclaimer_flag": False,
        "suggested_category_slug": "cryptocurrency",
        "tags": [],
        "seo_en": {
            "seo_title": "t",
            "seo_description": "d",
            "slug": "s",
            "og_title": "o",
            "og_description": "od",
            "focus_keyphrase": "bitcoin",
            "keywords": ["bitcoin"],
        },
        "seo_ru": {
            "seo_title": "титул с $1,600",
            "seo_description": "описание",
            "slug": "s",
            "og_title": "o",
            "og_description": "od",
            "focus_keyphrase": "биткоин",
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

    result = RewriteResultSchema.model_validate(
        payload, context={"locales": ["en", "ru"]}
    )
    assert "$1 600" in result.body_ru
    assert "$1,600" not in result.body_ru
    assert "$1 600" in result.title_ru
    assert "$1 600" in result.seo_ru.seo_title
