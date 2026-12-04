"""Chrome Sponsored/Partner false-positive detection."""

from __future__ import annotations

from common.theme_chrome_fp import is_chrome_sponsor_false_positive_error


def test_detects_aj_and_tc_chrome_errors():
    assert is_chrome_sponsor_false_positive_error(
        "Al Jazeera помечено как «Sponsored», а содержание касается Bill C-39."
    )
    assert is_chrome_sponsor_false_positive_error("TechCrunch page is labeled: «Partner Content».")
    assert is_chrome_sponsor_false_positive_error(
        "The Al Jazeera source is marked 'Sponsored' indicating promotional content"
    )
    assert is_chrome_sponsor_false_positive_error(
        "sponsored/partner source marker «in partnership with»"
    )
    assert not is_chrome_sponsor_false_positive_error("body_ru too short")
    assert not is_chrome_sponsor_false_positive_error("theme_sources_too_thin:614<1000")
    assert not is_chrome_sponsor_false_positive_error(None)
