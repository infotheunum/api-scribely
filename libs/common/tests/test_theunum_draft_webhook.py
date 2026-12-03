from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from common.theunum_draft_webhook import draft_ready_payload, notify_draft_ready


def test_draft_ready_payload() -> None:
    draft = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        generation_mode="manual",
        generation_meta={"theme_job_id": "job-1", "active_topic_id": "topic-1"},
        title_ru="Заголовок",
        title_en="Title",
        status="ready_for_review",
        created_at=None,
        content_generated_at=None,
        trace_id="tr",
    )
    payload = draft_ready_payload(draft)
    assert payload["draft_id"] == draft.id
    assert payload["generation_mode"] == "manual"
    assert payload["title"] == "Заголовок"
    assert payload["theme_job_id"] == "job-1"


def test_notify_skips_without_url(monkeypatch) -> None:
    monkeypatch.delenv("THEUNUM_DRAFT_READY_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("THEUNUM_API_BASE_URL", raising=False)
    assert notify_draft_ready(SimpleNamespace(id="x")) is False


def test_notify_posts(monkeypatch) -> None:
    monkeypatch.setenv("THEUNUM_API_BASE_URL", "https://api.example")
    monkeypatch.setenv("THEUNUM_INTEGRATION_TOKEN", "secret")
    draft = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        generation_mode="auto",
        generation_meta={},
        title_ru="",
        title_en="Hello",
        status="ready_for_review",
        created_at=None,
        content_generated_at=None,
        trace_id=None,
    )
    response = MagicMock()
    response.status_code = 200
    response.text = "ok"
    with patch("common.theunum_draft_webhook.httpx.post", return_value=response) as post:
        assert notify_draft_ready(draft) is True
    assert post.call_args.args[0] == "https://api.example/api/v1/webhooks/scribely/drafts"
    assert post.call_args.kwargs["json"]["title"] == "Hello"
