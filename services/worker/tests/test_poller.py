from __future__ import annotations

from datetime import UTC, datetime, timedelta

from common.fulltext import ArticleFetch
from db.enums import SourceTier, SourceType
from db.models import RawItem, Source
from worker_app.ingestion.circuit_breaker import CONSECUTIVE_FAILURE_THRESHOLD
from worker_app.ingestion.poller import due_sources, poll_due_sources, poll_source
from worker_app.ingestion.rss_connector import FeedFetchError, ParsedEntry


def _make_source(clean_db, **overrides) -> Source:
    defaults = dict(
        name="Test Source",
        url="https://example.com/feed",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
        poll_interval_seconds=900,
    )
    defaults.update(overrides)
    source = Source(**defaults)
    clean_db.add(source)
    clean_db.commit()
    clean_db.refresh(source)
    return source


def test_poll_source_creates_raw_items_and_is_idempotent(clean_db, monkeypatch):
    source = _make_source(clean_db)
    entries = [
        ParsedEntry(
            external_id="guid-1",
            url="https://example.com/1",
            title="Article 1",
            summary="A" * 700,
            published_at=None,
        ),
        ParsedEntry(
            external_id="guid-2",
            url="https://example.com/2",
            title="Article 2",
            summary="short",
            published_at=None,
        ),
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="fetched full text"),
    )

    created = poll_source(clean_db, source)
    assert created == 2
    assert clean_db.query(RawItem).count() == 2

    # second poll of the same entries must not duplicate (idempotency)
    created_again = poll_source(clean_db, source)
    assert created_again == 0
    assert clean_db.query(RawItem).count() == 2


def test_poll_source_fetches_full_text_for_summary_only_tier1(clean_db, monkeypatch):
    source = _make_source(clean_db, tier=SourceTier.TIER_1)
    entries = [
        ParsedEntry(
            external_id="guid-short",
            url="https://example.com/short",
            title="Short",
            summary="short teaser",
            published_at=None,
        )
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="the real full article"),
    )

    poll_source(clean_db, source)

    raw_item = clean_db.query(RawItem).one()
    assert raw_item.is_full_text is True
    assert raw_item.body == "the real full article"


def test_poll_source_fetches_full_text_for_short_tier2(clean_db, monkeypatch):
    source = _make_source(clean_db, tier=SourceTier.TIER_2)
    entries = [
        ParsedEntry(
            external_id="guid-t2",
            url="https://example.com/t2",
            title="T2",
            summary="teaser only",
            published_at=None,
        )
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="tier2 full article body " * 20),
    )
    poll_source(clean_db, source)
    raw_item = clean_db.query(RawItem).one()
    assert raw_item.is_full_text is True
    assert "tier2 full" in raw_item.body


def test_poll_source_skip_rss_body_requires_fetch(clean_db, monkeypatch):
    source = _make_source(
        clean_db,
        tier=SourceTier.TIER_3,
        config={"skip_rss_body": True},
    )
    entries = [
        ParsedEntry(
            external_id="guid-skip",
            url="https://example.com/skip",
            title="Skip RSS",
            summary="y" * 2000,
            published_at=None,
        )
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="from html only"),
    )
    poll_source(clean_db, source)
    assert clean_db.query(RawItem).one().body == "from html only"


def test_poll_source_long_rss_skips_fetch(clean_db, monkeypatch):
    source = _make_source(clean_db, tier=SourceTier.TIER_2)
    long_body = "L" * 1500
    entries = [
        ParsedEntry(
            external_id="guid-long",
            url="https://example.com/long",
            title="Long",
            summary=long_body,
            published_at=None,
        )
    ]
    calls: list[str] = []

    def _fetch(url, **kwargs):
        calls.append(url)
        return ArticleFetch(text="should not use")

    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_article", _fetch)
    poll_source(clean_db, source)
    assert calls == []
    assert clean_db.query(RawItem).one().body == long_body
    assert clean_db.query(RawItem).one().is_full_text is False


def test_poll_source_records_failure_and_trips_breaker(clean_db, monkeypatch):
    source = _make_source(clean_db)

    def _raise(*args, **kwargs):
        raise FeedFetchError("boom")

    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", _raise)

    for _ in range(CONSECUTIVE_FAILURE_THRESHOLD):
        created = poll_source(clean_db, source)
        assert created == 0

    clean_db.refresh(source)
    assert source.consecutive_failures == CONSECUTIVE_FAILURE_THRESHOLD
    assert source.paused_until is not None
    assert due_sources(clean_db) == []


def test_due_sources_excludes_not_yet_due(clean_db):
    _make_source(clean_db, name="Just polled", poll_interval_seconds=3600)
    clean_db.query(Source).filter_by(name="Just polled").update(
        {"last_polled_at": datetime.now(UTC)}
    )
    _make_source(
        clean_db,
        name="Overdue",
        url="https://example.com/feed2",
        poll_interval_seconds=60,
    )
    clean_db.query(Source).filter_by(name="Overdue").update(
        {"last_polled_at": datetime.now(UTC) - timedelta(hours=1)}
    )
    clean_db.commit()

    due = due_sources(clean_db)
    assert [s.name for s in due] == ["Overdue"]


def test_poll_source_skips_entries_older_than_max_age(clean_db, monkeypatch):
    source = _make_source(clean_db)
    now = datetime.now(UTC)
    entries = [
        ParsedEntry(
            external_id="old",
            url="https://example.com/old",
            title="Week old",
            summary="A" * 700,
            published_at=now - timedelta(hours=60),
        ),
        ParsedEntry(
            external_id="fresh",
            url="https://example.com/fresh",
            title="Fresh",
            summary="B" * 700,
            published_at=now - timedelta(hours=12),
        ),
        ParsedEntry(
            external_id="no-date",
            url="https://example.com/nodate",
            title="No date",
            summary="C" * 700,
            published_at=None,
        ),
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="fetched full text"),
    )

    created = poll_source(clean_db, source)

    assert created == 2
    ids = {item.external_id for item in clean_db.query(RawItem).all()}
    assert ids == {"fresh", "no-date"}


def test_poll_source_skips_video_pages(clean_db, monkeypatch):
    source = _make_source(clean_db)
    entries = [
        ParsedEntry(
            external_id="video",
            url="https://www.bloomberg.com/news/videos/2026-10-12/nobel-prize-video",
            title="Watch this",
            summary="A short video blurb with no article.",
            published_at=None,
        ),
        ParsedEntry(
            external_id="article",
            url="https://www.bloomberg.com/news/articles/2026-10-12/goldman-note",
            title="Goldman note",
            summary="short",
            published_at=None,
        ),
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(text="the article body"),
    )

    created = poll_source(clean_db, source)

    assert created == 1
    raw_item = clean_db.query(RawItem).one()
    assert raw_item.external_id == "article"
    assert raw_item.body == "the article body"


def test_poll_source_skips_withheld_article_body(clean_db, monkeypatch):
    source = _make_source(clean_db)
    entries = [
        ParsedEntry(
            external_id="metered",
            url="https://thedefiant.io/news/security/ledger",
            title="Ledger",
            summary="short lede",
            published_at=None,
        )
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        "worker_app.ingestion.poller.fetch_article",
        lambda *a, **kw: ArticleFetch(withheld=True),
    )

    created = poll_source(clean_db, source)

    assert created == 0
    assert clean_db.query(RawItem).count() == 0


def test_poll_source_dedupes_duplicate_guids_inside_one_feed(clean_db, monkeypatch):
    """Eurostat-style feeds repeat the same dataset URL many times in one RSS."""
    source = _make_source(clean_db, tier=SourceTier.TIER_2)
    entries = [
        ParsedEntry(
            external_id="https://example.com/dataset/A",
            url="https://example.com/dataset/A",
            title="A1",
            summary="x",
            published_at=None,
        ),
        ParsedEntry(
            external_id="https://example.com/dataset/A",
            url="https://example.com/dataset/A",
            title="A2",
            summary="y",
            published_at=None,
        ),
        ParsedEntry(
            external_id="https://example.com/dataset/B",
            url="https://example.com/dataset/B",
            title="B",
            summary="z",
            published_at=None,
        ),
    ]
    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", lambda *a, **kw: entries)

    created = poll_source(clean_db, source)

    assert created == 2
    assert clean_db.query(RawItem).count() == 2


def test_poll_due_sources_continues_after_one_source_blows_up(clean_db, monkeypatch):
    bad = _make_source(clean_db, name="Eurostat boom", url="https://example.com/bad")
    _make_source(
        clean_db,
        name="Normal feed",
        url="https://example.com/good",
        poll_interval_seconds=1,
    )
    clean_db.query(Source).update({"last_polled_at": datetime.now(UTC) - timedelta(hours=1)})
    clean_db.commit()

    def _fetch(url, **kwargs):
        if "bad" in url:
            return [
                ParsedEntry(
                    external_id="dup",
                    url="https://example.com/dup",
                    title="Dup",
                    summary="x",
                    published_at=None,
                )
            ]
        return [
            ParsedEntry(
                external_id="ok-1",
                url="https://example.com/ok-1",
                title="Ok",
                summary="body",
                published_at=None,
            )
        ]

    monkeypatch.setattr("worker_app.ingestion.poller.fetch_feed_entries", _fetch)

    from worker_app.ingestion import poller as poller_mod

    real_poll = poller_mod.poll_source

    def _leaky(db, source):
        if source.id == bad.id:
            raise RuntimeError("boom mid-poll")
        return real_poll(db, source)

    monkeypatch.setattr(poller_mod, "poll_source", _leaky)

    results = poll_due_sources(clean_db)
    assert results.get("Eurostat boom") == 0
    assert results.get("Normal feed") == 1
    assert clean_db.query(RawItem).filter_by(external_id="ok-1").count() == 1
