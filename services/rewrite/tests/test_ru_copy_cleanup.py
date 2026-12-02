from __future__ import annotations

from common.ru_copy_cleanup import normalize_ru_copy_cleanup
from rewrite_app.rewrite.schemas import RewriteResultSchema


def test_ai_models_hyphenated():
    assert normalize_ru_copy_cleanup("мощных ИИ моделей") == "мощных ИИ-моделей"
    assert normalize_ru_copy_cleanup("серия ИИ модели") == "серия ИИ-модели"


def test_glued_cyrillic_names_split():
    assert "Джастина Дрейка" in normalize_ru_copy_cleanup("оценка ДжастинаДрейка")


def test_schema_applies_ru_copy_cleanup():
    ru_body = (
        "Оценка ДжастинаДрейка и мощных ИИ моделей.\n\n"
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
        "title_en": "Bitcoin Surges Past Key Level as ETF Inflows Accelerate",
        "body_en": en_body,
        "title_ru": "Биткоин вырос на фоне спроса",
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
            "seo_title": "титул",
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
    assert "Джастина Дрейка" in result.body_ru
    assert "ИИ-моделей" in result.body_ru
