from __future__ import annotations

from rewrite_app.prompt.style_guide import BODY_MIN_CHARS
from rewrite_app.rewrite.schemas import RewriteResultSchema


def _base_payload(**overrides):
    payload = {
        "title_en": "Bitcoin Surges Past $120,000 as ETF Inflows Accelerate",
        "body_en": "x" * BODY_MIN_CHARS,
        "title_ru": "Биткоин превысил $120,000 на фоне роста притоков в ETF",
        "body_ru": "y" * BODY_MIN_CHARS,
        "title_en_variants": [],
        "title_ru_variants": [],
        "sponsor_flag": False,
        "press_release_flag": False,
        "disclaimer_flag": True,
        "suggested_category_slug": "crypto",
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
    payload.update(overrides)
    return payload


def test_schema_normalizes_three_paragraph_bodies():
    # Keep three paragraphs but meet hard-gate length.
    pad = "x" * ((BODY_MIN_CHARS // 3) + 10)
    body = f"Lead {pad}.\n\nMiddle {pad}.\n\nClosing {pad}."
    result = RewriteResultSchema.model_validate(
        _base_payload(body_en=body, body_ru=body),
        context={"locales": ["en", "ru"]},
    )
    assert result.body_en.count("\n\n") == 2
    assert result.body_ru.count("\n\n") == 2
    assert len(result.body_en) >= BODY_MIN_CHARS


def test_schema_normalizes_unicode_spaces_in_titles():
    title = "Lazarus moved $30\u202fмлн through Hyperliquid"
    result = RewriteResultSchema.model_validate(
        _base_payload(title_en=title, title_ru=title),
        context={"locales": ["en", "ru"]},
    )
    assert "\u202f" not in result.title_en
    assert result.title_en == "Lazarus moved $30 млн through Hyperliquid"
    assert result.title_ru == result.title_en


def test_schema_ru_only_clears_en_fields():
    result = RewriteResultSchema.model_validate(
        _base_payload(),
        context={"locales": ["ru"]},
    )
    assert result.title_en == ""
    assert result.body_en == ""
    assert len(result.body_ru) >= BODY_MIN_CHARS
    assert len(result.title_ru) >= 10


def test_schema_accepts_body_over_soft_max():
    from rewrite_app.prompt.style_guide import BODY_SOFT_MAX_CHARS

    long_body = "x" * (BODY_SOFT_MAX_CHARS + 400)
    # Keep three paragraphs for the length-ok case.
    long_body = f"{long_body[:600]}\n\n{long_body[600:1200]}\n\n{long_body[1200:]}"
    result = RewriteResultSchema.model_validate(
        _base_payload(body_en=long_body, body_ru=long_body),
        context={"locales": ["en", "ru"]},
    )
    assert len(result.body_en) > BODY_SOFT_MAX_CHARS


def test_schema_rejects_body_below_hard_min():
    import pytest
    from pydantic import ValidationError

    short = "Lead.\n\nMiddle.\n\nClosing."
    assert len(short) < BODY_MIN_CHARS
    with pytest.raises(ValidationError, match="at least"):
        RewriteResultSchema.model_validate(
            _base_payload(body_en=short, body_ru=short),
            context={"locales": ["en", "ru"]},
        )


def _three_paragraph_body(total_chars: int) -> str:
    """Build a 3-paragraph body with exact character length (incl. \\n\\n)."""
    # Two separators contribute 4 chars ("\n\n" × 2).
    payload = total_chars - 4
    assert payload > 0
    a = payload // 3
    b = payload // 3
    c = payload - a - b
    return f"{'я' * a}\n\n{'я' * b}\n\n{'я' * c}"


def test_schema_accepts_body_near_miss_under_hard_min():
    """1431 vs 1500 must not dead-letter after length-editor burns."""
    from common.rewrite_body_limits import BODY_NEAR_MISS_CHARS

    near = BODY_MIN_CHARS - BODY_NEAR_MISS_CHARS + 1  # e.g. 1401
    body = _three_paragraph_body(near)
    assert len(body) == near
    assert near < BODY_MIN_CHARS
    assert near + BODY_NEAR_MISS_CHARS >= BODY_MIN_CHARS

    result = RewriteResultSchema.model_validate(
        _base_payload(body_en=body, body_ru=body),
        context={"locales": ["en", "ru"]},
    )
    assert len(result.body_ru) == near


def test_schema_rejects_body_beyond_near_miss_slack():
    import pytest
    from common.rewrite_body_limits import BODY_NEAR_MISS_CHARS
    from pydantic import ValidationError

    too_short = BODY_MIN_CHARS - BODY_NEAR_MISS_CHARS - 1  # e.g. 1399
    body = _three_paragraph_body(too_short)
    assert len(body) == too_short
    with pytest.raises(ValidationError, match="at least"):
        RewriteResultSchema.model_validate(
            _base_payload(body_en=body, body_ru=body),
            context={"locales": ["en", "ru"]},
        )


def test_schema_accepts_sparse_floor_from_orchestrator_context():
    from common.rewrite_body_limits import SPARSE_BODY_MIN_CHARS

    body = "x" * SPARSE_BODY_MIN_CHARS
    body = f"{body[:300]}\n\n{body[300:600]}\n\n{body[600:]}"

    result = RewriteResultSchema.model_validate(
        _base_payload(body_en=body, body_ru=body),
        context={"locales": ["en", "ru"], "body_min_chars": SPARSE_BODY_MIN_CHARS},
    )

    assert len(result.body_ru) >= SPARSE_BODY_MIN_CHARS
    assert len(result.body_ru) < BODY_MIN_CHARS


def test_schema_rejects_below_sparse_absolute_floor():
    import pytest
    from common.rewrite_body_limits import SPARSE_BODY_MIN_CHARS
    from pydantic import ValidationError

    short = "Lead.\n\nMiddle.\n\nClosing."
    assert len(short) < SPARSE_BODY_MIN_CHARS
    with pytest.raises(ValidationError, match="at least"):
        RewriteResultSchema.model_validate(
            _base_payload(body_en=short, body_ru=short),
            context={"locales": ["en", "ru"], "body_min_chars": 100},
        )


def test_schema_normalizes_paired_russian_quotes_to_guillemets():
    result = RewriteResultSchema.model_validate(
        _base_payload(title_ru='"Гравити Фолз" вернется на платформу'),
        context={"locales": ["ru"]},
    )
    assert result.title_ru == "«Гравити Фолз» вернется на платформу"


def test_schema_rejects_cjk_characters_in_russian_public_copy():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="CJK"):
        RewriteResultSchema.model_validate(
            _base_payload(title_ru="Биткоин多个 вырос на рынке"), context={"locales": ["ru"]}
        )
