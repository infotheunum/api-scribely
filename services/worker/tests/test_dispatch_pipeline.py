from __future__ import annotations

from unittest.mock import MagicMock, patch

import grpc
from db.app_settings import set_setting
from db.enums import DraftStatus, QuarantineReason, SourceTier, SourceType, TopicStatus
from db.models import (
    AppSetting,
    ClusterContext,
    ClusterQuarantine,
    Draft,
    DraftRevision,
    NewsCluster,
    RawItem,
    Source,
)
from scribely.rewrite.v1 import rewrite_pb2
from worker_app.dispatch.pipeline import (
    DISPATCH_BATCH_SIZE,
    FAILED_QUEUE_SETTING_KEY,
    TARGET_PER_HOUR_SETTING_KEY,
    run_dispatch_cycle,
)


def _source(db, name="s") -> Source:
    source = Source(
        name=name,
        url=f"https://example.com/{name}",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _cluster(db, source, *, score=10.0) -> NewsCluster:
    cluster = NewsCluster(trace_id="t", priority_score=score, topic_status=TopicStatus.IN_TOPIC)
    db.add(cluster)
    db.commit()
    db.add(
        RawItem(
            source_id=source.id,
            external_id=f"item-{cluster.id}",
            url=f"https://example.com/{cluster.id}",
            title="Some headline",
            body=("Article body with enough source mass for rewrite. " * 8).strip(),
            language="en",
            trace_id="t",
            cluster_id=cluster.id,
        )
    )
    db.commit()
    db.refresh(cluster)
    return cluster


def _fake_enrich_response(cluster_id) -> rewrite_pb2.EnrichClusterResponse:
    return rewrite_pb2.EnrichClusterResponse(
        context=rewrite_pb2.ClusterContext(
            cluster_id=str(cluster_id),
            facts=[rewrite_pb2.ExtractedFact(kind="who", text="Someone")],
            press_release=False,
            regulated=True,
            market_sensitive=False,
            fact_conflict=False,
        )
    )


def _fake_rewrite_response() -> rewrite_pb2.RewriteClusterResponse:
    return rewrite_pb2.RewriteClusterResponse(
        draft=rewrite_pb2.DraftContent(
            title_en="x" * 20,
            body_en="x" * 200,
            title_ru="y" * 20,
            body_ru="y" * 200,
            attribution_urls=["https://example.com/a"],
            suggested_category_slug="cryptocurrency",
            tags=[rewrite_pb2.TagCandidate(slug="etf", name="ETF")],
            seo_en=rewrite_pb2.SeoPack(seo_title="t", keywords=["k"]),
            seo_ru=rewrite_pb2.SeoPack(seo_title="t", keywords=["k"]),
            image_brief=rewrite_pb2.ImageBrief(image_brief="b", image_alt="a"),
        ),
        prompt_version_id="",
        rewrite_usage=rewrite_pb2.LlmUsage(key_alias="key_1", model="m"),
        translate_usage=rewrite_pb2.LlmUsage(key_alias="key_1", model="m"),
    )


def _patched_stub(enrich_side_effect=None, rewrite_side_effect=None):
    stub = MagicMock()
    stub.EnrichCluster.side_effect = enrich_side_effect
    stub.RewriteCluster.side_effect = rewrite_side_effect
    return patch("worker_app.dispatch.pipeline.rewrite_stub", return_value=stub), stub


def _no_sponsor_probe():
    return patch("worker_app.dispatch.pipeline.probe_page_sponsor_marker", return_value=None)


def test_dispatch_persists_draft_and_revision(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))
    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(cluster.id),
        rewrite_side_effect=lambda req, **kw: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats == {"dispatched": 1, "failed": 0}
    draft = clean_db.query(Draft).one()
    assert draft.cluster_id == cluster.id
    # DRAFTING, not READY_FOR_REVIEW — the Policy/Compliance Checker
    # (Фаза 5, worker_app/compliance/pipeline.py) gates it next tick.
    assert draft.status == DraftStatus.DRAFTING
    assert draft.title_en == "x" * 20
    assert draft.pending_tags == [{"slug": "etf", "name": "ETF"}]
    assert draft.rewrite_llm_key_alias == "key_1"
    assert draft.rewrite_llm_model == "m"
    assert draft.translate_llm_key_alias == "key_1"
    assert draft.translate_llm_model == "m"
    assert draft.content_generated_at is not None
    revision = clean_db.query(DraftRevision).one()
    assert revision.draft_id == draft.id
    assert revision.kind == "ai_generated"
    ctx = clean_db.get(ClusterContext, cluster.id)
    assert ctx is not None
    assert ctx.regulated is True


def test_draft_insert_without_explicit_content_generated_at(clean_db):
    """Regression: flush before apply_rewrite_content must not NOT NULL."""
    cluster = _cluster(clean_db, _source(clean_db))
    draft = Draft(cluster_id=cluster.id, trace_id="t")
    clean_db.add(draft)
    clean_db.flush()
    assert draft.content_generated_at is not None
    clean_db.commit()


def test_dispatch_skips_clusters_that_already_have_a_draft(clean_db):
    source = _source(clean_db)
    already_drafted = _cluster(clean_db, source, score=99)
    fresh = _cluster(clean_db, source, score=1)
    clean_db.add(
        Draft(cluster_id=already_drafted.id, trace_id="t", status=DraftStatus.READY_FOR_REVIEW)
    )
    clean_db.commit()

    seen_cluster_ids = []

    def _enrich(req, **kw):
        seen_cluster_ids.append(req.cluster_id)
        return _fake_enrich_response(fresh.id)

    patcher, stub = _patched_stub(
        enrich_side_effect=_enrich, rewrite_side_effect=lambda req, **kw: _fake_rewrite_response()
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats["dispatched"] == 1
    assert seen_cluster_ids == [str(fresh.id)]


def test_dispatch_leaves_cluster_undrafted_on_rpc_failure(clean_db):
    _cluster(clean_db, _source(clean_db))
    error = grpc.RpcError()
    error.code = lambda: grpc.StatusCode.UNAVAILABLE
    error.details = lambda: "all OpenRouter keys exhausted"
    patcher, stub = _patched_stub(enrich_side_effect=error)
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats == {"dispatched": 0, "failed": 1}
    assert clean_db.query(Draft).count() == 0


def test_dispatch_defers_cluster_after_second_rpc_failure(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))
    error = grpc.RpcError()
    error.code = lambda: grpc.StatusCode.UNAVAILABLE
    error.details = lambda: "rewrite provider unavailable"
    patcher, stub = _patched_stub(enrich_side_effect=error)

    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 1}
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 1}
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 0}

    queue = clean_db.get(AppSetting, FAILED_QUEUE_SETTING_KEY).value
    assert queue[str(cluster.id)]["failures"] == 2
    assert stub.EnrichCluster.call_count == 2


def test_dispatch_respects_batch_size_cap(clean_db):
    source = _source(clean_db)
    for i in range(DISPATCH_BATCH_SIZE + 2):
        _cluster(clean_db, source, score=float(i))

    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(req.cluster_id),
        rewrite_side_effect=lambda req, **kw: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats["dispatched"] == DISPATCH_BATCH_SIZE


def test_dispatch_batch_size_honors_app_setting_override(clean_db):
    source = _source(clean_db)
    for i in range(5):
        _cluster(clean_db, source, score=float(i))
    set_setting(clean_db, "dispatch.batch_size", 2)
    clean_db.commit()

    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(req.cluster_id),
        rewrite_side_effect=lambda req, **kw: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats["dispatched"] == 2


def test_dispatch_stops_after_daily_draft_cap(clean_db):
    source = _source(clean_db)
    already_created = _cluster(clean_db, source, score=99)
    _cluster(clean_db, source, score=1)
    clean_db.add(Draft(cluster_id=already_created.id, trace_id="today"))
    set_setting(clean_db, "queue.daily_limit", 1)
    clean_db.commit()

    patcher, stub = _patched_stub()
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats == {"dispatched": 0, "failed": 0}
    stub.EnrichCluster.assert_not_called()


def test_dispatch_stops_after_hourly_target(clean_db):
    source = _source(clean_db)
    already_created = _cluster(clean_db, source, score=99)
    _cluster(clean_db, source, score=1)
    clean_db.add(Draft(cluster_id=already_created.id, trace_id="this-hour"))
    set_setting(clean_db, TARGET_PER_HOUR_SETTING_KEY, 1)
    clean_db.commit()

    patcher, stub = _patched_stub()
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        stats = run_dispatch_cycle(clean_db)

    assert stats == {"dispatched": 0, "failed": 0}
    stub.EnrichCluster.assert_not_called()


def test_dispatch_defers_short_rewrite_instead_of_permanently_blocking(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))
    error = grpc.RpcError()
    error.code = lambda: grpc.StatusCode.FAILED_PRECONDITION
    error.details = lambda: "body_ru must be at least 1700 chars (got 900)"
    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(cluster.id),
        rewrite_side_effect=error,
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 1}
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 1}
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 0}

    assert clean_db.get(AppSetting, "dispatch.short_rewrite_blocklist") is None
    assert (
        clean_db.get(AppSetting, FAILED_QUEUE_SETTING_KEY).value[str(cluster.id)]["failures"] == 2
    )
    assert stub.RewriteCluster.call_count == 2


def test_dispatch_quarantines_core_political_cluster_before_rewrite(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))

    def _political_response(_request, **_kwargs):
        response = _fake_enrich_response(cluster.id)
        response.context.political_core = True
        response.context.exclusion_evidence = "Главная тема — выборы"
        return response

    patcher, stub = _patched_stub(
        enrich_side_effect=_political_response,
        rewrite_side_effect=lambda _request, **_kwargs: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        patch("worker_app.dispatch.pipeline.probe_page_sponsor_marker", return_value=None),
    ):
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 0}

    quarantine = clean_db.query(ClusterQuarantine).one()
    assert quarantine.cluster_id == cluster.id
    assert quarantine.reason == QuarantineReason.POLITICAL_CORE
    stub.RewriteCluster.assert_not_called()


def test_dispatch_quarantines_sponsored_body_marker_before_enrich(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))
    item = clean_db.query(RawItem).filter_by(cluster_id=cluster.id).one()
    item.body = "[COMPLIANCE: sponsored_or_partner — «Sponsored»]\n\n" + (
        "Product launch details for corporate networks. " * 10
    )
    clean_db.commit()

    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(cluster.id),
        rewrite_side_effect=lambda req, **kw: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        _no_sponsor_probe(),
    ):
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 0}

    quarantine = clean_db.query(ClusterQuarantine).one()
    assert quarantine.reason == QuarantineReason.PROMOTIONAL_OR_PARTNER
    assert "Sponsored" in quarantine.evidence
    stub.EnrichCluster.assert_not_called()
    stub.RewriteCluster.assert_not_called()


def test_dispatch_quarantines_sponsored_page_probe_before_enrich(clean_db):
    cluster = _cluster(clean_db, _source(clean_db))
    patcher, stub = _patched_stub(
        enrich_side_effect=lambda req, **kw: _fake_enrich_response(cluster.id),
        rewrite_side_effect=lambda req, **kw: _fake_rewrite_response(),
    )
    with (
        patcher,
        patch("worker_app.dispatch.pipeline.build_rewrite_channel"),
        patch(
            "worker_app.dispatch.pipeline.probe_page_sponsor_marker",
            return_value="Sponsored",
        ) as probe,
    ):
        assert run_dispatch_cycle(clean_db) == {"dispatched": 0, "failed": 0}
        probe.assert_called()

    quarantine = clean_db.query(ClusterQuarantine).one()
    assert quarantine.reason == QuarantineReason.PROMOTIONAL_OR_PARTNER
    stub.EnrichCluster.assert_not_called()
