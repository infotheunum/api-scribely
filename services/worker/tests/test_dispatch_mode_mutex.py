from __future__ import annotations

from unittest.mock import MagicMock, patch

from common.dispatch_mode import set_dispatch_mode
from db.enums import DispatchMode, SourceTier, SourceType, TopicStatus
from db.models import NewsCluster, RawItem, Source
from worker_app.dispatch.pipeline import run_dispatch_cycle
from worker_app.dispatch.theme_pipeline import run_theme_rewrite_cycle


def _seed_cluster(db) -> NewsCluster:
    source = Source(
        name="s",
        url="https://example.com/s",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    db.add(source)
    db.commit()
    cluster = NewsCluster(
        trace_id="t",
        priority_score=10.0,
        topic_status=TopicStatus.IN_TOPIC,
        embedding=[0.1] * 8,
    )
    db.add(cluster)
    db.commit()
    db.add(
        RawItem(
            source_id=source.id,
            external_id=f"item-{cluster.id}",
            url=f"https://example.com/{cluster.id}",
            title="Headline about markets",
            body=("Article body with enough source mass for rewrite. " * 8).strip(),
            language="en",
            trace_id="t",
            cluster_id=cluster.id,
            embedding=[0.1] * 8,
        )
    )
    db.commit()
    db.refresh(cluster)
    return cluster


def test_manual_mode_skips_auto_dispatch(clean_db):
    _seed_cluster(clean_db)
    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    clean_db.commit()

    stub = MagicMock()
    with (
        patch("worker_app.dispatch.pipeline.rewrite_stub", return_value=stub),
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        patch("worker_app.dispatch.pipeline.probe_page_sponsor_marker", return_value=None),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats.get("skipped") == "mode_manual"
    stub.EnrichCluster.assert_not_called()


def test_auto_mode_skips_theme_rewrite(clean_db):
    set_dispatch_mode(clean_db, DispatchMode.AUTO)
    clean_db.commit()
    stats = run_theme_rewrite_cycle(clean_db)
    assert stats.get("skipped") == "mode_auto"


def test_auto_mode_still_runs_hourly_active_topics_rebuild(clean_db):
    """Trends snapshot is once/hour in auto; only theme LLM stays manual-only."""
    from worker_app.scheduler import _run_active_topics_tick

    set_dispatch_mode(clean_db, DispatchMode.AUTO)
    clean_db.commit()
    with (
        patch("worker_app.scheduler.new_session", return_value=clean_db),
        patch(
            "common.active_topics_rebuild.run_active_topics_rebuild",
            return_value={"built_rows": 7},
        ) as rebuild,
    ):
        _run_active_topics_tick()
    rebuild.assert_called_once_with(clean_db)


def test_manual_theme_rewrite_runs_outside_generation_hours(clean_db, monkeypatch):
    """Queued Admin jobs must process on weekends / outside hours."""
    from worker_app.scheduler import _run_dispatch_tick

    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    clean_db.commit()
    monkeypatch.setattr(
        "worker_app.scheduler.generation_allowed",
        lambda _session: False,
    )
    with (
        patch("worker_app.scheduler.new_session", return_value=clean_db),
        patch(
            "worker_app.dispatch.theme_pipeline.run_theme_rewrite_cycle",
            return_value={"dispatched": 1, "failed": 0},
        ) as theme,
        patch("worker_app.dispatch.pipeline.run_dispatch_cycle") as auto,
    ):
        _run_dispatch_tick()
    theme.assert_called_once_with(clean_db)
    auto.assert_not_called()


def test_auto_dispatch_still_gated_outside_hours(clean_db, monkeypatch):
    from worker_app.scheduler import _run_dispatch_tick

    set_dispatch_mode(clean_db, DispatchMode.AUTO)
    clean_db.commit()
    monkeypatch.setattr(
        "worker_app.scheduler.generation_allowed",
        lambda _session: False,
    )
    with (
        patch("worker_app.scheduler.new_session", return_value=clean_db),
        patch("worker_app.dispatch.pipeline.run_dispatch_cycle") as auto,
        patch("worker_app.dispatch.theme_pipeline.run_theme_rewrite_cycle") as theme,
    ):
        _run_dispatch_tick()
    auto.assert_not_called()
    theme.assert_not_called()
