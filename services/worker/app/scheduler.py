from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from common.generation_hours import generation_allowed
from common.pipeline_telemetry import record_worker_heartbeat
from db.app_settings import get_setting
from worker_app.db import new_session
from worker_app.settings import WorkerSettings

logger = logging.getLogger(__name__)

# A tick just checks which sources are due (per their own
# poll_interval_seconds, ТЗ §4.1) and polls those — the tick itself can
# run often and cheaply.
POLL_TICK_SECONDS = 60

# Independent on/off switches per stage (ТЗ §4.21, Admin Settings) — an
# operator can pause e.g. just dispatch (a prompt is burning free-tier
# quota) without touching ingestion, or vice versa, without a redeploy.
# Checked fresh every tick, same as every other AppSetting.
_STAGE_SETTING_KEYS = {
    "poll": "pipeline.poll_enabled",
    "cluster": "pipeline.cluster_enabled",
    "filter": "pipeline.filter_enabled",
    "dispatch": "pipeline.dispatch_enabled",
    "compliance": "pipeline.compliance_enabled",
    "archival": "pipeline.archival_enabled",
}

# Outside working hours skip continuous ingest/cluster/filter/dispatch so
# Postgres/worker stop burning ~2 vCPU overnight (regression since #390).
# Compliance stays on for leftover DRAFTING. Manual «Обновить темы» still
# poll+cluster+rebuild via `_run_manual_active_topics_refresh` (no hours gate).
_GENERATION_STAGES = frozenset({"poll", "cluster", "filter", "dispatch"})


def _stage_enabled(session, stage: str) -> bool:
    if not bool(get_setting(session, _STAGE_SETTING_KEYS[stage], True)):
        return False
    if stage in _GENERATION_STAGES and not generation_allowed(session):
        return False
    return True


def _heartbeat() -> None:
    session = new_session()
    try:
        record_worker_heartbeat(session)
    except Exception:
        logger.exception("worker heartbeat failed")
    finally:
        session.close()


def _run_cluster_tick() -> None:
    """Cross-language clustering (ТЗ §4.2) — separate job so slow CPU
    embedding does not block poll/filter/dispatch."""
    from worker_app.dedup.clustering import run_clustering_cycle
    from worker_app.dedup.embeddings import release_embedding_model

    _heartbeat()
    session = new_session()
    try:
        if _stage_enabled(session, "cluster"):
            stats = run_clustering_cycle(session)
            if stats["attached"] or stats["created"]:
                logger.info("clustering tick: %s", stats)
            # Drop torch after every tick — one encode burst per minute is
            # enough reuse; keeping MiniLM resident all shift burns ~$20/mo RAM.
            release_embedding_model()
        else:
            # Outside generation hours (or cluster paused): free torch RSS.
            release_embedding_model()
    except Exception:
        logger.exception("clustering tick failed unexpectedly")
    finally:
        session.close()


def _run_poll_tick() -> None:
    from worker_app.filter.pipeline import run_filter_cycle
    from worker_app.ingestion.poller import poll_due_sources
    from worker_app.lifecycle.archival import run_archival_cycle

    _heartbeat()
    session = new_session()
    try:
        if _stage_enabled(session, "poll"):
            results = poll_due_sources(session)
            if results:
                logger.info("poll tick: %s", results)
    except Exception:
        logger.exception("poll tick failed unexpectedly")
    finally:
        session.close()

    # Topic filter + priority scoring (ТЗ §4.3) — clustering runs in a
    # parallel scheduler job; filter picks up clusters as they appear.
    session = new_session()
    try:
        if _stage_enabled(session, "filter"):
            stats = run_filter_cycle(session)
            if stats["classified"]:
                logger.info("filter tick: %s", stats)
    except Exception:
        logger.exception("filter tick failed unexpectedly")
    finally:
        session.close()

    # TTL-архивация (ТЗ §4.20, §6.5, Фаза 6) — a draft that sat in
    # READY_FOR_REVIEW past the TTL without a human decision archives
    # itself; cheap query, fine to run every tick like everything else.
    # Not gated by generation hours — cleanup must keep working overnight.
    session = new_session()
    try:
        if _stage_enabled(session, "archival"):
            stats = run_archival_cycle(session)
            if stats["archived"]:
                logger.info("archival tick: %s", stats)
    except Exception:
        logger.exception("archival tick failed unexpectedly")
    finally:
        session.close()

    # Drop stale raw_item / orphan clusters — keeps Postgres CPU down without
    # touching drafts or in-flight theme jobs. Also overnight-safe.
    session = new_session()
    try:
        if _stage_enabled(session, "archival"):
            from worker_app.lifecycle.data_purge import run_data_purge_cycle

            purge_stats = run_data_purge_cycle(session)
            if any(purge_stats.get(k) for k in ("raw_items", "clusters", "embeddings_cleared")):
                logger.info("data purge tick: %s", purge_stats)
    except Exception:
        logger.exception("data purge tick failed unexpectedly")
    finally:
        session.close()


def _run_compliance_tick() -> None:
    """Promote DRAFTING → review queue independently of RSS poll.

    Compliance used to run at the end of `_run_poll_tick`. A long poll
    (>1 min over ~200 feeds) skipped subsequent ticks, then similarity
    embeddings OOMed the container — drafts stayed in drafting forever
    and Export `/drafts/today` looked empty while status said ok.
    """
    from worker_app.compliance.pipeline import run_compliance_cycle

    _heartbeat()
    session = new_session()
    try:
        if _stage_enabled(session, "compliance"):
            stats = run_compliance_cycle(session)
            if stats["reviewed"]:
                logger.info("compliance tick: %s", stats)
    except Exception:
        logger.exception("compliance tick failed unexpectedly")
    finally:
        session.close()


def _run_dispatch_tick() -> None:
    """Keep slow LLM calls independent from RSS polling and classification.

    Auto dispatch stays behind generation hours. Manual theme-rewrite Queue
    runs whenever editors enqueued jobs — weekends included.
    """
    from common.dispatch_mode import is_auto_dispatch, is_manual_dispatch
    from worker_app.dispatch.pipeline import run_dispatch_cycle
    from worker_app.dispatch.theme_pipeline import run_theme_rewrite_cycle

    _heartbeat()
    session = new_session()
    try:
        dispatch_toggle = bool(get_setting(session, _STAGE_SETTING_KEYS["dispatch"], True))
        if not dispatch_toggle:
            return
        if is_manual_dispatch(session):
            stats = run_theme_rewrite_cycle(session)
            if stats.get("dispatched") or stats.get("failed") or stats.get("cleared_stale"):
                logger.info("theme rewrite tick: %s", stats)
        elif is_auto_dispatch(session) and generation_allowed(session):
            stats = run_dispatch_cycle(session)
            if stats.get("dispatched") or stats.get("failed"):
                logger.info("dispatch tick: %s", stats)
    except Exception:
        logger.exception("dispatch tick failed unexpectedly")
    finally:
        session.close()


def _run_manual_active_topics_refresh() -> None:
    """Admin «Обновить темы сейчас»: poll+cluster+filter then rebuild.

    Only off-hours ingest path: scheduled poll/cluster sleep outside generation
    hours; this job ignores hours so a click still refreshes Trends.
    """
    from common.active_topics_rebuild import (
        consume_manual_active_topics_refresh,
        run_active_topics_rebuild,
    )
    from worker_app.dedup.clustering import run_clustering_cycle
    from worker_app.dedup.embeddings import release_embedding_model
    from worker_app.filter.pipeline import run_filter_cycle
    from worker_app.ingestion.poller import poll_due_sources

    session = new_session()
    try:
        if not consume_manual_active_topics_refresh(session):
            return
        session.commit()
        # Stage toggles still apply; generation_hours does NOT.
        if bool(get_setting(session, _STAGE_SETTING_KEYS["poll"], True)):
            poll_stats = poll_due_sources(session)
            if poll_stats:
                logger.info("manual trends refresh poll: %s", poll_stats)
        if bool(get_setting(session, _STAGE_SETTING_KEYS["cluster"], True)):
            cluster_stats = run_clustering_cycle(session)
            if cluster_stats.get("attached") or cluster_stats.get("created"):
                logger.info("manual trends refresh cluster: %s", cluster_stats)
            release_embedding_model()
        if bool(get_setting(session, _STAGE_SETTING_KEYS["filter"], True)):
            filter_stats = run_filter_cycle(session)
            if filter_stats:
                logger.info("manual trends refresh filter: %s", filter_stats)
        stats = run_active_topics_rebuild(session)
        logger.info("manual trends refresh rebuild: %s", stats)
    except Exception:
        session.rollback()
        logger.exception("manual active_topics refresh failed")
    finally:
        session.close()


def _run_active_topics_tick() -> None:
    """Hourly Актуальная тема snapshot — every hour 24/7 in auto and manual.

    Theme-rewrite LLM queue stays manual-only; Trends rebuild is shared so
    editors always see a continuous list while auto dispatch keeps writing drafts.
    """
    from common.active_topics_rebuild import run_active_topics_rebuild
    from common.dispatch_mode import get_dispatch_mode

    _heartbeat()
    session = new_session()
    try:
        mode = get_dispatch_mode(session).value
        stats = run_active_topics_rebuild(session)
        logger.info(
            "active_topics tick: mode=%s built=%s",
            mode,
            stats.get("built_rows"),
        )
    except Exception:
        session.rollback()
        logger.exception("active_topics tick failed unexpectedly")
    finally:
        session.close()


def _run_categories_sync_tick() -> None:
    from worker_app.sync.theunum_categories import run_theunum_categories_sync_if_due

    _heartbeat()
    session = new_session()
    try:
        stats = run_theunum_categories_sync_if_due(session, WorkerSettings())
        if stats:
            logger.info("categories sync tick: %s", stats)
    except Exception:
        logger.exception("categories sync tick failed unexpectedly")
    finally:
        session.close()


def build_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler()
    scheduler.add_job(_run_poll_tick, "interval", seconds=POLL_TICK_SECONDS, id="poll_pipeline")
    scheduler.add_job(
        _run_cluster_tick,
        "interval",
        seconds=POLL_TICK_SECONDS,
        id="cluster_dedup",
        max_instances=1,
    )
    scheduler.add_job(
        _run_dispatch_tick,
        "interval",
        seconds=POLL_TICK_SECONDS,
        id="rewrite_dispatch",
        max_instances=3,
        coalesce=True,
    )
    scheduler.add_job(
        _run_compliance_tick,
        "interval",
        seconds=POLL_TICK_SECONDS,
        id="compliance_gate",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _run_categories_sync_tick,
        "interval",
        hours=1,
        id="theunum_categories_sync",
    )
    # Manual «Обновить темы» flag from Admin/API → poll+rebuild within ~15s.
    scheduler.add_job(
        _run_manual_active_topics_refresh,
        "interval",
        seconds=15,
        id="active_topics_manual_refresh",
        max_instances=1,
        coalesce=True,
    )
    # Актуальная тема: every hour 24/7 Europe/Minsk (auto + manual) so the
    # Trends list stays continuous outside business hours too.
    scheduler.add_job(
        _run_active_topics_tick,
        "cron",
        minute=0,
        timezone="Europe/Minsk",
        id="active_topics_hourly",
        max_instances=1,
        coalesce=True,
    )
    return scheduler
