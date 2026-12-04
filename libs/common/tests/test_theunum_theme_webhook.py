from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from common.theunum_theme_webhook import notify_theme_rewrite, theme_rewrite_payload


def test_theme_rewrite_payload_serializes_job() -> None:
    job = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        status="done",
        title="Hello",
        active_topic_id="22222222-2222-2222-2222-222222222222",
        draft_id="33333333-3333-3333-3333-333333333333",
        angle=None,
        error=None,
        queued_by="editor",
        queued_at=None,
        started_at=None,
        finished_at=None,
        trace_id="tr",
    )
    payload = theme_rewrite_payload(job)
    assert payload["job_id"] == job.id
    assert payload["status"] == "done"
    assert payload["draft_id"] == job.draft_id
    assert payload["generation_mode"] == "manual"
    assert payload["can_retry"] is False
    assert payload["reason_code"] is None


def test_theme_rewrite_payload_short_body_failure_hints() -> None:
    job = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        status="failed",
        title="Short",
        active_topic_id=None,
        draft_id=None,
        angle=None,
        error=(
            "Короткий текст (body_ru) — черновик не принят. "
            "Перегенерируйте вручную или пропустите тему."
        ),
        queued_by=None,
        queued_at=None,
        started_at=None,
        finished_at=None,
        trace_id=None,
    )
    payload = theme_rewrite_payload(job)
    assert payload["can_retry"] is True
    assert payload["can_skip"] is True
    assert payload["can_accept"] is False
    assert payload["reason_code"] == "rewrite_body_too_short"
    assert payload["generation_attempt"] == 1


def test_theme_rewrite_payload_strips_raw_grpc_short_body() -> None:
    job = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        status="failed",
        title="BTC",
        active_topic_id=None,
        draft_id=None,
        angle=None,
        error=(
            "grpc:StatusCode.FAILED_PRECONDITION:[reason=rewrite_body_too_short] "
            "body_ru must be at least 1500 chars (got 905)"
        ),
        queued_by=None,
        queued_at=None,
        started_at=None,
        finished_at=None,
        trace_id=None,
    )
    payload = theme_rewrite_payload(job)
    assert payload["reason_code"] == "rewrite_body_too_short"
    assert payload["error"].startswith("Короткий текст")
    assert "grpc:" not in payload["error"]


def test_notify_skips_without_url(monkeypatch) -> None:
    monkeypatch.delenv("THEUNUM_THEME_REWRITE_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("THEUNUM_API_BASE_URL", raising=False)
    assert notify_theme_rewrite(SimpleNamespace(id="x", status="done", title="")) is False


def test_notify_posts_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("THEUNUM_API_BASE_URL", "https://api.example")
    monkeypatch.setenv("THEUNUM_INTEGRATION_TOKEN", "secret")
    job = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        status="in_flight",
        title="T",
        active_topic_id=None,
        draft_id=None,
        angle=None,
        error=None,
        queued_by=None,
        queued_at=None,
        started_at=None,
        finished_at=None,
        trace_id=None,
    )
    response = MagicMock()
    response.status_code = 200
    response.text = "ok"
    with patch("common.theunum_theme_webhook.httpx.post", return_value=response) as post:
        assert notify_theme_rewrite(job) is True
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args[0] == "https://api.example/api/v1/webhooks/scribely/theme-rewrite"
    assert kwargs["headers"]["Authorization"] == "Bearer secret"
    assert kwargs["json"]["status"] == "in_flight"
