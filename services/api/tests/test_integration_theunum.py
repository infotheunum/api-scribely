from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from db.app_settings import set_setting
from db.enums import DraftStatus, SourceTier, SourceType
from db.models import Draft, DraftExportLog, NewsCluster, PromptVersion, RawItem, Source
from sqlalchemy import func, select

INTEGRATION_TOKEN = "test-theunum-integration-token"
AUTH_HEADERS = {"Authorization": f"Bearer {INTEGRATION_TOKEN}"}


@pytest.fixture(autouse=True)
def integration_token(monkeypatch):
    monkeypatch.setenv("THEUNUM_INTEGRATION_TOKEN", INTEGRATION_TOKEN)


@pytest.fixture(autouse=True)
def mock_rewrite_reachable(monkeypatch):
    """Integration meta/status tests don't run a real rewrite gRPC server."""
    monkeypatch.setattr(
        "api_app.integrations.pipeline_status.check_rewrite_health",
        lambda _channel: True,
    )


def _source(db) -> Source:
    source = Source(
        name="Export Wire",
        url="https://example.com/export-feed",
        type=SourceType.RSS,
        tier=SourceTier.TIER_1,
        language="en",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _cluster(db, source) -> NewsCluster:
    cluster = NewsCluster(trace_id="export-t", topic="Криптовалюты")
    db.add(cluster)
    db.commit()
    db.add(
        RawItem(
            source_id=source.id,
            external_id=f"export-{cluster.id}",
            url=f"https://example.com/export/{cluster.id}",
            title="Source headline",
            body="Source body",
            language="en",
            trace_id="export-t",
            cluster_id=cluster.id,
        )
    )
    db.commit()
    db.refresh(cluster)
    return cluster


def _draft(db, cluster, **overrides) -> Draft:
    defaults = dict(
        cluster_id=cluster.id,
        title_en="Bitcoin ETF inflows hit record",
        body_en="English body " * 20,
        title_ru="Приток в Bitcoin ETF",
        body_ru="Русский текст " * 20,
        attribution_urls=["https://example.com/a"],
        trace_id="export-t",
        status=DraftStatus.READY_FOR_REVIEW,
    )
    defaults.update(overrides)
    draft = Draft(**defaults)
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft


def test_integration_requires_token(client, clean_db):
    resp = client.get("/integrations/theunum/v1/drafts")
    assert resp.status_code == 401


def test_integration_accepts_x_theunum_service_token_header(client, clean_db):
    resp = client.get(
        "/integrations/theunum/v1/drafts",
        headers={"X-Theunum-Service-Token": INTEGRATION_TOKEN},
    )
    assert resp.status_code == 200


def test_integration_not_configured_returns_503(client, clean_db, monkeypatch):
    from api_app.auth import integration as integration_auth

    class _UnsetToken:
        theunum_integration_token = ""

    monkeypatch.setattr(integration_auth, "ApiSettings", lambda: _UnsetToken())
    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert resp.status_code == 503


def test_list_pagination_cursor(client, clean_db):
    source = _source(clean_db)
    cluster1 = _cluster(clean_db, source)
    cluster2 = _cluster(clean_db, source)
    older = _draft(clean_db, cluster1, title_en="Older draft title here xx")
    newer = _draft(clean_db, cluster2, title_en="Newer draft title here xx")
    older.content_generated_at = datetime.now(UTC) - timedelta(hours=1)
    newer.content_generated_at = datetime.now(UTC)
    clean_db.commit()

    first_page = client.get(
        "/integrations/theunum/v1/drafts?limit=1",
        headers=AUTH_HEADERS,
    )
    assert first_page.status_code == 200
    body = first_page.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["id"] == str(newer.id)
    assert body["has_more"] is True
    assert body["next_cursor"] is not None

    second_page = client.get(
        f"/integrations/theunum/v1/drafts?limit=1&cursor={body['next_cursor']}",
        headers=AUTH_HEADERS,
    )
    assert second_page.status_code == 200
    page2 = second_page.json()
    assert len(page2["items"]) == 1
    assert page2["items"][0]["id"] == str(older.id)


def test_list_empty_queue_meta(client, clean_db):
    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["has_more"] is False
    assert body["meta"]["reason_code"] == "queue_empty"


def test_list_defaults_to_output_locales_ru(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(
        clean_db,
        cluster,
        body_en="Lead paragraph one.\n\nMiddle paragraph two.\n\nClosing paragraph three.",
        body_ru="Лид абзац.\n\nСередина абзац.\n\nФинал абзац.",
    )

    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == str(draft.id)
    assert items[0]["title_en"] == ""
    assert items[0]["title_ru"]
    assert items[0]["body_en"] == ""
    assert items[0]["body_en_html"] == ""
    assert "\n\n" in items[0]["body_ru"]
    assert items[0]["body_ru_html"].count("<p>") == 3
    assert items[0]["consumed_at"] is None
    assert resp.json()["meta"]["language"] == "ru"


def test_list_language_all_returns_bilingual(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(
        clean_db,
        cluster,
        body_en="Lead paragraph one.\n\nMiddle paragraph two.\n\nClosing paragraph three.",
        body_ru="Лид абзац.\n\nСередина абзац.\n\nФинал абзац.",
    )

    resp = client.get("/integrations/theunum/v1/drafts?language=all", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == str(draft.id)
    assert items[0]["title_en"]
    assert items[0]["title_ru"]
    assert "\n\n" in items[0]["body_en"]
    assert items[0]["body_en_html"].startswith("<p>")
    assert items[0]["body_en_html"].count("<p>") == 3
    assert items[0]["body_ru_html"].count("<p>") == 3


def test_export_includes_prompt_version_metadata(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    prompt_version = PromptVersion(
        template="system prompt v5",
        notes="v5 — editorial quality",
        status="active",
    )
    clean_db.add(prompt_version)
    clean_db.commit()
    draft = _draft(clean_db, cluster, prompt_version_id=prompt_version.id)

    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)

    assert resp.status_code == 200
    exported = resp.json()["items"][0]["prompt_version"]
    assert exported["id"] == str(prompt_version.id)
    assert exported["label"] == "v5 — editorial quality"
    assert exported["created_at"]
    assert resp.json()["items"][0]["id"] == str(draft.id)


def test_list_orders_newest_content_generated_first(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    older = _draft(clean_db, cluster, title_en="Older generated draft title xx")
    newer = _draft(clean_db, cluster, title_en="Newer generated draft title xx")
    older.content_generated_at = datetime.now(UTC) - timedelta(hours=2)
    newer.content_generated_at = datetime.now(UTC)
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/drafts?limit=10", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()["items"]]
    assert ids.index(str(newer.id)) < ids.index(str(older.id))


def test_list_filters_by_generated_since(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    fresh = _draft(clean_db, cluster, title_en="Fresh draft title here today")
    stale = _draft(clean_db, cluster, title_en="Stale draft title here today")
    stale.content_generated_at = datetime.now(UTC) - timedelta(days=30)
    clean_db.commit()

    since = (
        (datetime.now(UTC) - timedelta(days=1))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    resp = client.get(
        f"/integrations/theunum/v1/drafts?generated_since={since}",
        headers=AUTH_HEADERS,
    )
    assert resp.status_code == 200
    ids = {item["id"] for item in resp.json()["items"]}
    assert str(fresh.id) in ids
    assert str(stale.id) not in ids


def test_list_includes_content_generated_at(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(clean_db, cluster)
    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    item = resp.json()["items"][0]
    assert item["content_generated_at"]
    assert item["updated_at"]
    assert item["created_at"]
    assert item["id"] == str(draft.id)


def test_list_freshness_today_excludes_yesterday(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    fresh = _draft(clean_db, cluster, title_en="Today draft title here now")
    stale = _draft(clean_db, cluster, title_en="Yesterday draft title here now")
    # Regen of an old draft must not enter the today queue.
    stale.created_at = datetime.now(UTC) - timedelta(days=1)
    stale.content_generated_at = datetime.now(UTC)
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/drafts?freshness=today",
        headers=AUTH_HEADERS,
    )
    assert resp.status_code == 200
    body = resp.json()
    ids = {item["id"] for item in body["items"]}
    assert str(fresh.id) in ids
    assert str(stale.id) not in ids
    assert body["meta"]["freshness"] == "today"
    assert body["meta"]["created_since"]


def test_drafts_today_endpoint(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(clean_db, cluster, title_en="Today shortcut draft title")
    resp = client.get("/integrations/theunum/v1/drafts/today", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["id"] == str(draft.id)


def test_list_freshness_48h(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    fresh = _draft(clean_db, cluster, title_en="Recent draft title here now")
    stale = _draft(clean_db, cluster, title_en="Old draft title here now")
    stale.created_at = datetime.now(UTC) - timedelta(hours=72)
    stale.content_generated_at = datetime.now(UTC)
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/drafts?freshness=48h",
        headers=AUTH_HEADERS,
    )
    body = resp.json()
    ids = {item["id"] for item in body["items"]}
    assert str(fresh.id) in ids
    assert str(stale.id) not in ids
    assert body["meta"]["freshness"] == "48h"
    assert body["meta"]["created_since"]


def test_list_uses_admin_default_freshness(client, clean_db):
    from common.integration_export_settings import DEFAULT_FRESHNESS_KEY
    from db.app_settings import set_setting

    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    fresh = _draft(clean_db, cluster, title_en="Today draft from admin default")
    stale = _draft(clean_db, cluster, title_en="Yesterday draft excluded by admin")
    stale.created_at = datetime.now(UTC) - timedelta(days=1)
    stale.content_generated_at = datetime.now(UTC)
    set_setting(clean_db, DEFAULT_FRESHNESS_KEY, "today")
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    ids = {item["id"] for item in body["items"]}
    assert str(fresh.id) in ids
    assert str(stale.id) not in ids
    assert body["meta"]["freshness_source"] == "admin_default"
    assert body["meta"]["freshness"] == "today"


def test_export_schema_endpoint(client, clean_db):
    resp = client.get("/integrations/theunum/v1/export-schema", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["defaults"]["default_freshness"] == ""
    assert len(body["filters"]) >= 7
    assert len(body["unsupported"]) >= 10
    assert body["endpoints"]["list"].endswith("/drafts")


def test_list_uses_admin_default_limit(client, clean_db):
    from common.integration_export_settings import DEFAULT_LIMIT_KEY

    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    for i in range(3):
        _draft(clean_db, cluster, title_en=f"Draft number {i} for limit test")
    set_setting(clean_db, DEFAULT_LIMIT_KEY, 2)
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 2
    assert body["meta"]["limit"] == 2
    assert body["meta"]["limit_source"] == "admin_default"
    assert body["has_more"] is True


def test_mark_consumed_excludes_from_list(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(clean_db, cluster)

    mark = client.post(
        f"/integrations/theunum/v1/drafts/{draft.id}/mark-consumed",
        headers=AUTH_HEADERS,
        json={"theunum_reference_id": "theunum-42"},
    )
    assert mark.status_code == 200
    assert mark.json()["marked"] == 1

    unconsumed = client.get(
        "/integrations/theunum/v1/drafts?consumed=false",
        headers=AUTH_HEADERS,
    )
    assert unconsumed.json()["items"] == []

    # Omit consumed → still returns marked drafts (debug / ignore consume flag).
    all_today = client.get("/integrations/theunum/v1/drafts", headers=AUTH_HEADERS)
    assert len(all_today.json()["items"]) == 1
    assert all_today.json()["items"][0]["id"] == str(draft.id)
    assert all_today.json()["items"][0]["consumed_at"] is not None

    export_log = clean_db.get(DraftExportLog, draft.id)
    assert export_log is not None
    assert export_log.theunum_reference_id == "theunum-42"


def test_mark_consumed_batch_idempotent(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(clean_db, cluster)

    payload = {"items": [{"draft_id": str(draft.id), "theunum_reference_id": "x"}]}
    first = client.post(
        "/integrations/theunum/v1/drafts/mark-consumed",
        headers=AUTH_HEADERS,
        json=payload,
    )
    second = client.post(
        "/integrations/theunum/v1/drafts/mark-consumed",
        headers=AUTH_HEADERS,
        json=payload,
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert clean_db.scalar(select(func.count()).select_from(DraftExportLog)) == 1


def test_status_reports_degraded_openrouter(client, clean_db):
    set_setting(
        clean_db,
        "pipeline.last_error_code",
        "openrouter_payment_required",
        description="test",
    )
    set_setting(
        clean_db,
        "pipeline.last_error_message",
        "OpenRouter error: insufficient credits",
        description="test",
    )
    set_setting(clean_db, "pipeline.last_dispatch_failed", 2, description="test")
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/status", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["openrouter"]["last_error_code"] == "openrouter_payment_required"


def test_status_alerts_when_drafts_stuck_in_drafting(client, clean_db):
    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    draft = _draft(clean_db, cluster, status=DraftStatus.DRAFTING)
    draft.created_at = datetime.now(UTC) - timedelta(minutes=15)
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/drafts/today", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["meta"]["reason_code"] == "drafts_stuck_drafting"
    assert body["meta"]["pipeline_status"] == "degraded"
    assert body["meta"]["drafting_drafts"] == 1


def test_status_alerts_when_worker_heartbeat_stale(client, clean_db):
    set_setting(
        clean_db,
        "pipeline.last_worker_heartbeat_at",
        (datetime.now(UTC) - timedelta(minutes=20)).isoformat(),
        description="test",
    )
    clean_db.commit()

    resp = client.get("/integrations/theunum/v1/status", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["reason_code"] == "worker_stale"
    assert body["pipeline_status"] == "degraded"
    assert body["queue"]["worker_stale"] is True


def test_empty_batch_mark_consumed(client, clean_db):
    resp = client.post(
        "/integrations/theunum/v1/drafts/mark-consumed",
        headers=AUTH_HEADERS,
        json={"items": []},
    )
    assert resp.status_code == 200
    assert resp.json()["marked"] == 0


def test_integration_manual_burst_and_generation_hours(client, clean_db):
    hours = client.get(
        "/integrations/theunum/v1/pipeline/generation-hours",
        headers=AUTH_HEADERS,
    )
    assert hours.status_code == 200
    assert "manual_burst" in hours.json()

    burst = client.post(
        "/integrations/theunum/v1/pipeline/manual-burst",
        headers=AUTH_HEADERS,
        json={"quota": 10, "ttl_hours": 2},
    )
    assert burst.status_code == 200
    body = burst.json()
    assert body["quota"] == 10
    assert body["remaining"] == 10
    assert body["active"] is True

    hours2 = client.get(
        "/integrations/theunum/v1/pipeline/generation-hours",
        headers=AUTH_HEADERS,
    )
    assert hours2.status_code == 200
    assert hours2.json()["manual_burst"]["active"] is True

    stopped = client.delete(
        "/integrations/theunum/v1/pipeline/manual-burst",
        headers=AUTH_HEADERS,
    )
    assert stopped.status_code == 200
    assert stopped.json()["cancelled"] is True


def test_integration_put_generation_hours(client, clean_db):
    updated = client.put(
        "/integrations/theunum/v1/pipeline/generation-hours",
        headers=AUTH_HEADERS,
        json={
            "enabled": True,
            "timezone": "Europe/Minsk",
            "weekend_daily_limit": 20,
            "weekday_daily_limit": 120,
            "days": [
                {"weekday": i, "enabled": True, "start_hour": 7, "end_hour": 17} for i in range(7)
            ],
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["weekday_daily_limit"] == 120
    assert body["weekend_daily_limit"] == 20
    assert body["days"][0]["start_hour"] == 7


def test_integration_dispatch_pacing(client, clean_db):
    got = client.get(
        "/integrations/theunum/v1/pipeline/dispatch-pacing",
        headers=AUTH_HEADERS,
    )
    assert got.status_code == 200
    assert "target_per_hour" in got.json()
    assert "max_item_age_hours" in got.json()

    updated = client.put(
        "/integrations/theunum/v1/pipeline/dispatch-pacing",
        headers=AUTH_HEADERS,
        json={"target_per_hour": 10, "max_item_age_hours": 20},
    )
    assert updated.status_code == 200
    assert updated.json() == {"target_per_hour": 10, "max_item_age_hours": 20}

    again = client.get(
        "/integrations/theunum/v1/pipeline/dispatch-pacing",
        headers=AUTH_HEADERS,
    )
    assert again.status_code == 200
    assert again.json() == {"target_per_hour": 10, "max_item_age_hours": 20}


def _picked_topic_with_failed_job(db):
    from common.dispatch_mode import set_dispatch_mode
    from db.enums import (
        ActiveTopicSnapshotStatus,
        DispatchMode,
        ThemeRewriteJobStatus,
    )
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob

    set_dispatch_mode(db, DispatchMode.MANUAL)
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Retryable theme",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=["Retryable theme"],
        member_refs=[
            {
                "raw_item_id": str(__import__("uuid").uuid4()),
                "title": "Retryable theme",
                "url": "https://example.com/retry",
            }
        ],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    db.add(topic)
    db.flush()
    job = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title=topic.title,
        llm_model="gpt-4.1-mini",
        angle="prior-angle",
        error="boom",
        queued_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    db.add(job)
    db.commit()
    db.refresh(topic)
    db.refresh(job)
    return topic, job


def test_integration_return_active_topic_after_failure(client, clean_db):
    from db.enums import ActiveTopicSnapshotStatus
    from db.models import ActiveTopicSnapshot

    topic, _job = _picked_topic_with_failed_job(clean_db)
    resp = client.post(
        "/integrations/theunum/v1/pipeline/active-topics/return",
        headers=AUTH_HEADERS,
        json={"active_topic_id": str(topic.id)},
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "active_topic_id": str(topic.id),
        "status": ActiveTopicSnapshotStatus.ACTIVE,
    }
    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.ACTIVE

    again = client.post(
        "/integrations/theunum/v1/pipeline/active-topics/return",
        headers=AUTH_HEADERS,
        json={"active_topic_id": str(topic.id)},
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "active_topic_not_picked"
    assert clean_db.get(ActiveTopicSnapshot, topic.id).status == ActiveTopicSnapshotStatus.ACTIVE


def test_integration_dismiss_active_topics(client, clean_db):
    from common.dispatch_mode import set_dispatch_mode
    from db.enums import ActiveTopicSnapshotStatus, DispatchMode
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob
    from sqlalchemy import select

    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    a = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Dismiss A",
        score=2.0,
        material_count=3,
        source_count=2,
        headlines=["A"],
        member_refs=[{"raw_item_id": str(__import__("uuid").uuid4())}],
        status=ActiveTopicSnapshotStatus.ACTIVE,
    )
    b = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Dismiss B",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=["B"],
        member_refs=[{"raw_item_id": str(__import__("uuid").uuid4())}],
        status=ActiveTopicSnapshotStatus.ACTIVE,
    )
    clean_db.add_all([a, b])
    clean_db.commit()

    resp = client.post(
        "/integrations/theunum/v1/pipeline/active-topics/dismiss",
        headers=AUTH_HEADERS,
        json={"active_topic_ids": [str(a.id), str(b.id)]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert {row["active_topic_id"] for row in body["dismissed"]} == {
        str(a.id),
        str(b.id),
    }
    assert body["failed"] == []
    clean_db.refresh(a)
    clean_db.refresh(b)
    assert a.status == ActiveTopicSnapshotStatus.PICKED
    assert b.status == ActiveTopicSnapshotStatus.PICKED
    assert clean_db.scalar(select(ThemeRewriteJob).limit(1)) is None

    listed = client.get(
        "/integrations/theunum/v1/pipeline/active-topics",
        headers=AUTH_HEADERS,
    )
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json().get("items", [])}
    assert str(a.id) not in ids
    assert str(b.id) not in ids


def test_integration_list_dismisses_chrome_sponsor_fp_failed(client, clean_db):
    from common.dispatch_mode import set_dispatch_mode
    from common.theme_chrome_fp import DISMISS_REASON
    from db.enums import (
        ActiveTopicSnapshotStatus,
        DispatchMode,
        ThemeRewriteJobStatus,
    )
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob

    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=1,
        title="AJ Canada",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=["AJ Canada"],
        member_refs=[{"raw_item_id": str(__import__("uuid").uuid4())}],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.flush()
    job = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title="Carney",
        error="Al Jazeera помечено как «Sponsored», а содержание касается Bill C-39.",
        queued_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    clean_db.add(job)
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/pipeline/theme-rewrite",
        headers=AUTH_HEADERS,
    )
    assert resp.status_code == 200
    titles = {item["title"] for item in resp.json()["items"]}
    assert "Carney" not in titles
    clean_db.refresh(topic)
    clean_db.refresh(job)
    assert topic.status == ActiveTopicSnapshotStatus.ACTIVE
    assert job.status == ThemeRewriteJobStatus.CANCELLED
    assert job.error == DISMISS_REASON


def test_integration_list_theme_rewrite_dedupes_same_topic(client, clean_db):
    from common.dispatch_mode import set_dispatch_mode
    from db.enums import (
        ActiveTopicSnapshotStatus,
        DispatchMode,
        ThemeRewriteJobStatus,
    )
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob

    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=1,
        title="3,700 Bitcoin From Early Mining Rewards Move to SegWit",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=["btc"],
        member_refs=[{"raw_item_id": str(__import__("uuid").uuid4())}],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.flush()
    older = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title=topic.title,
        error="theme_sources_too_thin:614<1000",
        queued_at=datetime.now(UTC) - timedelta(minutes=30),
        finished_at=datetime.now(UTC) - timedelta(minutes=30),
    )
    newer = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title=topic.title,
        error="theme_sources_too_thin:614<1000",
        queued_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    clean_db.add_all([older, newer])
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/pipeline/theme-rewrite",
        headers=AUTH_HEADERS,
        params=[("status", "failed")],
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    topic_items = [i for i in items if i["title"] == topic.title]
    assert len(topic_items) == 1
    assert topic_items[0]["job_id"] == str(newer.id)


def test_integration_list_theme_rewrite_hides_old_failed(client, clean_db):
    from common.dispatch_mode import set_dispatch_mode
    from db.enums import (
        ActiveTopicSnapshotStatus,
        DispatchMode,
        ThemeRewriteJobStatus,
    )
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob

    set_dispatch_mode(clean_db, DispatchMode.MANUAL)
    topic = ActiveTopicSnapshot(
        built_at=datetime.now(UTC),
        window_hours=6,
        title="Old fail",
        score=1.0,
        material_count=3,
        source_count=2,
        headlines=["Old fail"],
        member_refs=[{"raw_item_id": str(__import__("uuid").uuid4())}],
        status=ActiveTopicSnapshotStatus.PICKED,
    )
    clean_db.add(topic)
    clean_db.flush()
    old = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title="yesterday",
        error="old",
        queued_at=datetime.now(UTC) - timedelta(days=2),
        finished_at=datetime.now(UTC) - timedelta(days=2),
    )
    fresh = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.FAILED,
        title="today",
        error="new",
        queued_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    live = ThemeRewriteJob(
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title="live",
        queued_at=datetime.now(UTC) - timedelta(days=3),
    )
    clean_db.add_all([old, fresh, live])
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/pipeline/theme-rewrite",
        headers=AUTH_HEADERS,
        params=[
            ("status", "queued"),
            ("status", "failed"),
        ],
    )
    assert resp.status_code == 200
    titles = {item["title"] for item in resp.json()["items"]}
    assert "today" in titles
    assert "live" in titles
    assert "yesterday" not in titles


def test_integration_retry_theme_rewrite_after_failure(client, clean_db):
    from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
    from db.models import ThemeRewriteJob
    from sqlalchemy import select

    topic, failed = _picked_topic_with_failed_job(clean_db)
    resp = client.post(
        "/integrations/theunum/v1/pipeline/theme-rewrite/retry",
        headers=AUTH_HEADERS,
        json={
            "active_topic_id": str(topic.id),
            "queued_by": "admin-retry",
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == ThemeRewriteJobStatus.QUEUED
    assert body["llm_model"] == "gpt-4.1-mini"
    assert body["job_id"] != str(failed.id)

    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.PICKED

    queued = clean_db.scalars(
        select(ThemeRewriteJob).where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
    ).all()
    assert len(queued) == 1
    assert queued[0].queued_by == "admin-retry"
    assert queued[0].angle == "prior-angle"

    # Second Повторить is idempotent — returns the same QUEUED job.
    again = client.post(
        "/integrations/theunum/v1/pipeline/theme-rewrite/retry",
        headers=AUTH_HEADERS,
        json={"active_topic_id": str(topic.id)},
    )
    assert again.status_code == 201
    assert again.json()["job_id"] == body["job_id"]
    assert again.json()["status"] == ThemeRewriteJobStatus.QUEUED


def test_integration_accept_theme_rewrite_from_preview(client, clean_db):
    from db.enums import (
        ActiveTopicSnapshotStatus,
        DraftStatus,
        GenerationMode,
        ThemeRewriteJobStatus,
    )
    from db.models import Draft, ThemeRewriteJob

    source = _source(clean_db)
    cluster = _cluster(clean_db, source)
    topic, job = _picked_topic_with_failed_job(clean_db)
    job.cluster_id = cluster.id
    job.trace_id = cluster.trace_id
    job.error = "body_ru must be at least 1500 chars (got 900)"
    job.result_preview = {
        "title_ru": "Роше кибератака",
        "title_en": "Roche cyberattack",
        "body_ru": "Короткий текст " * 40,
        "body_en": "Short body " * 40,
    }
    clean_db.commit()

    resp = client.post(
        "/integrations/theunum/v1/pipeline/theme-rewrite/accept",
        headers=AUTH_HEADERS,
        json={"job_id": str(job.id)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == ThemeRewriteJobStatus.DONE
    assert body["draft_id"]
    assert body["meta"]["accepted_from_preview"] is True
    assert body["meta"]["can_accept"] is False

    clean_db.refresh(job)
    assert job.status == ThemeRewriteJobStatus.DONE
    assert job.draft_id is not None
    draft = clean_db.get(Draft, job.draft_id)
    assert draft is not None
    assert draft.status == DraftStatus.DRAFTING
    assert draft.generation_mode == GenerationMode.MANUAL
    assert draft.generation_meta.get("accepted_from_preview") is True
    assert draft.body_ru.startswith("Короткий текст")
    clean_db.refresh(topic)
    assert topic.status == ActiveTopicSnapshotStatus.PICKED


def test_integration_accept_theme_rewrite_without_cluster(client, clean_db):
    from db.enums import ThemeRewriteJobStatus
    from db.models import Draft

    _topic, job = _picked_topic_with_failed_job(clean_db)
    job.result_preview = {"title_ru": "T", "body_ru": "body ok enough"}
    clean_db.commit()

    resp = client.post(
        "/integrations/theunum/v1/pipeline/theme-rewrite/accept",
        headers=AUTH_HEADERS,
        json={"job_id": str(job.id)},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == ThemeRewriteJobStatus.DONE
    clean_db.refresh(job)
    assert job.cluster_id is not None
    assert clean_db.get(Draft, job.draft_id) is not None


def test_integration_list_theme_rewrite_exposes_can_accept(client, clean_db):
    _topic, job = _picked_topic_with_failed_job(clean_db)
    job.result_preview = {"title_en": "T", "body_en": "enough text"}
    clean_db.commit()

    resp = client.get(
        "/integrations/theunum/v1/pipeline/theme-rewrite",
        headers=AUTH_HEADERS,
        params={"status": "failed"},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["meta"]["can_accept"] is True
    assert items[0]["meta"]["has_result_preview"] is True
