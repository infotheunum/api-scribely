from __future__ import annotations

from types import SimpleNamespace

from common.source_quality import (
    SOURCE_REF_LIMIT,
    rank_raw_items,
    should_fetch_article,
    source_min_body_chars,
    source_text_has_incomplete_markers,
    source_text_looks_incomplete,
)


def test_should_fetch_for_short_summary_any_tier_config() -> None:
    assert should_fetch_article(summary="short", looks_summary_only=True, config=None)
    assert should_fetch_article(summary="x" * 200, looks_summary_only=False, config=None)
    assert not should_fetch_article(
        summary="y" * 1200, looks_summary_only=False, config=None
    )
    assert should_fetch_article(
        summary="y" * 1200, looks_summary_only=False, config={"always_fetch": True}
    )
    assert should_fetch_article(
        summary="y" * 1200, looks_summary_only=False, config={"skip_rss_body": True}
    )


def test_source_min_body_chars_override() -> None:
    assert source_min_body_chars({"min_body_chars": 800}) == 800
    assert should_fetch_article(
        summary="z" * 900, looks_summary_only=False, config={"min_body_chars": 950}
    )


def test_incomplete_markers_vs_sparse() -> None:
    assert source_text_has_incomplete_markers("… Continue reading on our site")
    assert not source_text_has_incomplete_markers("Normal article about markets. " * 20)
    short = "x" * 200
    assert source_text_looks_incomplete(short, include_sparse=True)
    assert not source_text_looks_incomplete(short, include_sparse=False)


def test_rank_raw_items_prefers_fulltext_then_length() -> None:
    thin = SimpleNamespace(body="a" * 100, is_full_text=False, source=SimpleNamespace(tier=1))
    full_short = SimpleNamespace(
        body="b" * 200, is_full_text=True, source=SimpleNamespace(tier=3)
    )
    full_long = SimpleNamespace(
        body="c" * 2000, is_full_text=True, source=SimpleNamespace(tier=2)
    )
    ranked = rank_raw_items([thin, full_short, full_long], limit=SOURCE_REF_LIMIT)
    assert ranked[0] is full_long
    assert ranked[1] is full_short
    assert len(ranked) == 3
