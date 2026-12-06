from __future__ import annotations

from common.integration_reasons import theme_editor_error_message
from common.rewrite_body_limits import (
    THEME_MIN_SOURCE_CHARS,
    theme_member_source_chars,
    theme_sources_too_thin,
)


def test_theme_min_source_floor_is_one_thousand() -> None:
    from common.rewrite_body_limits import MIN_REWRITABLE_SOURCE_BODY_CHARS

    assert THEME_MIN_SOURCE_CHARS == 1000
    # Auto dispatch / rewrite servicer use the same floor as theme (no sparse teasers).
    assert MIN_REWRITABLE_SOURCE_BODY_CHARS == THEME_MIN_SOURCE_CHARS


def test_theme_member_source_chars_sums_body_chars() -> None:
    refs = [
        {"body_chars": 272},
        {"body_chars": 0},
        {"body": "  abc  "},
    ]
    assert theme_member_source_chars(refs) == 275
    assert theme_sources_too_thin(refs)
    assert not theme_sources_too_thin([{"body_chars": 1000}])


def test_theme_editor_message_for_thin_sources() -> None:
    msg = theme_editor_error_message("theme_sources_too_thin:272<1000")
    assert "272 < 1000" in msg
    assert "1000" in msg
    assert "Уберите" in msg or "источниках" in msg
