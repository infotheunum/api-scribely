from __future__ import annotations

from common.reading_time import (
    count_words,
    estimate_reading_time_min,
    reading_time_for_draft_bodies,
)


def test_estimate_empty_is_zero() -> None:
    assert estimate_reading_time_min("") == 0
    assert estimate_reading_time_min(None) == 0


def test_estimate_rounds_up_to_minutes() -> None:
    # 200 words → 1 min; 201 → 2 min at 200 wpm
    one = "word " * 200
    assert count_words(one) == 200
    assert estimate_reading_time_min(one) == 1
    assert estimate_reading_time_min("word " * 201) == 2


def test_reading_time_for_draft_bodies() -> None:
    en, ru = reading_time_for_draft_bodies(body_en="a " * 50, body_ru="б " * 400)
    assert en == 1
    assert ru == 2
