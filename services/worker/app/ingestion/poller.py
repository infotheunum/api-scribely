from __future__ import annotations

import logging
from datetime import UTC, datetime

from common.fulltext import fetch_article, is_video_page_url
from common.source_quality import should_fetch_article, source_config_bool
from common.tracing import new_trace_id
from db.enums import SourceType
from db.models import RawItem, Source
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from worker_app.filter.freshness import max_item_age_window
from worker_app.ingestion.circuit_breaker import is_paused, record_failure, record_success
from worker_app.ingestion.rss_connector import FeedFetchError, fetch_feed_entries

logger = logging.getLogger(__name__)


def due_sources(db: Session, *, now: datetime | None = None) -> list[Source]:
    """Active, not circuit-broken, RSS sources whose poll_interval has
    elapsed. API connectors (Уровень 2) are out of Phase 1 scope (План §3)."""
    now = now or datetime.now(UTC)
    candidates = db.scalars(
        select(Source).where(
            Source.is_active.is_(True),
            Source.deleted_at.is_(None),
            Source.type == SourceType.RSS,
        )
    ).all()
    due = []
    for source in candidates:
        if is_paused(source):
            continue
        if source.last_polled_at is None:
            due.append(source)
            continue
        elapsed = (now - source.last_polled_at).total_seconds()
        if elapsed >= source.poll_interval_seconds:
            due.append(source)
    return due


def _existing_external_ids(db: Session, source_id, external_ids: set[str]) -> set[str]:
    """One round-trip for the whole feed — per-entry EXISTS was both slow and
    blind to duplicates inside the same RSS payload (unflushed session rows)."""
    if not external_ids:
        return set()
    return set(
        db.scalars(
            select(RawItem.external_id).where(
                RawItem.source_id == source_id,
                RawItem.external_id.in_(external_ids),
            )
        )
    )


def poll_source(db: Session, source: Source) -> int:
    """Polls one source and persists new RawItems. Never raises — a
    single source's failure must not stop the rest of the cycle (ТЗ §5);
    failures are recorded against the circuit breaker instead."""
    trace_id = new_trace_id()
    try:
        entries = fetch_feed_entries(source.url, user_agent=source.config.get("user_agent"))
    except FeedFetchError:
        logger.warning("poll failed for source %s (%s)", source.name, source.id, exc_info=True)
        record_failure(db, source)
        db.commit()
        return 0

    now = datetime.now(UTC)
    age_window = max_item_age_window(db)
    cutoff = now - age_window
    created = 0
    skipped_stale = 0
    skipped_video = 0
    skipped_withheld = 0
    skipped_dup = 0

    feed_ids = {entry.external_id for entry in entries if entry.external_id}
    known_ids = _existing_external_ids(db, source.id, feed_ids)
    seen_in_batch: set[str] = set()

    try:
        for entry in entries:
            if is_video_page_url(entry.url):
                skipped_video += 1
                continue
            if (
                not entry.external_id
                or entry.external_id in known_ids
                or entry.external_id in seen_in_batch
            ):
                skipped_dup += 1
                continue
            # RSS feeds often keep 7–30 days of history. Only keep items inside
            # the editorial window (~1–2 days): older news must not enter rewrite.
            if entry.published_at is not None and entry.published_at < cutoff:
                skipped_stale += 1
                continue

            cfg = source.config if isinstance(source.config, dict) else {}
            body = "" if source_config_bool(cfg, "skip_rss_body") else (entry.summary or "")
            is_full_text = False
            # Fulltext for every tier when RSS is short/summary — not TIER_1 only.
            if should_fetch_article(
                summary=entry.summary,
                looks_summary_only=entry.looks_summary_only,
                config=cfg,
            ):
                fetched = fetch_article(entry.url, user_agent=cfg.get("user_agent"))
                if fetched.withheld:
                    skipped_withheld += 1
                    continue
                if fetched.text:
                    body = fetched.text
                    is_full_text = True
                elif source_config_bool(cfg, "skip_rss_body"):
                    # Must not store empty RSS when feed body is intentionally ignored.
                    skipped_withheld += 1
                    continue

            db.add(
                RawItem(
                    source_id=source.id,
                    external_id=entry.external_id,
                    url=entry.url,
                    title=entry.title or entry.url,
                    body=body,
                    is_full_text=is_full_text,
                    language=source.language,
                    published_at=entry.published_at,
                    trace_id=trace_id,
                )
            )
            seen_in_batch.add(entry.external_id)
            created += 1

        record_success(source)
        db.commit()
    except IntegrityError:
        # Race with another tick or a feed edge-case: never poison the session
        # or abort the rest of poll_due_sources.
        db.rollback()
        logger.warning(
            "poll unique-violation for source %s (%s) — skipped this cycle",
            source.name,
            source.id,
            exc_info=True,
        )
        try:
            record_failure(db, source)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("failed to record circuit-breaker after unique-violation")
        return 0
    except Exception:
        db.rollback()
        logger.exception("poll failed for source %s (%s)", source.name, source.id)
        try:
            record_failure(db, source)
            db.commit()
        except Exception:
            db.rollback()
        return 0

    logger.info(
        "polled source %s (%s): %d new items "
        "(%d skipped stale >%sh, %d skipped video, %d skipped withheld, %d skipped dup)",
        source.name,
        source.id,
        created,
        skipped_stale,
        int(age_window.total_seconds() // 3600),
        skipped_video,
        skipped_withheld,
        skipped_dup,
    )
    return created


def poll_due_sources(db: Session) -> dict[str, int]:
    """One scheduler tick: polls every source that's currently due.
    Returns {source_name: new_item_count} for logging/observability."""
    results: dict[str, int] = {}
    for source in due_sources(db):
        # Defense in depth: poll_source already swallows errors, but a bug
        # must not stop the remaining ~200 feeds for the whole minute.
        try:
            results[source.name] = poll_source(db, source)
        except Exception:
            db.rollback()
            logger.exception(
                "poll_source leaked for %s (%s) — continuing with other sources",
                source.name,
                source.id,
            )
            results[source.name] = 0
    return results
