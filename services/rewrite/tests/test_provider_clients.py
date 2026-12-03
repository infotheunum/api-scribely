from __future__ import annotations

import httpx
from rewrite_app.rewrite.openrouter_client import OpenRouterError
from rewrite_app.rewrite.provider_clients import call_anthropic, call_openai, call_qwen


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "err",
                request=httpx.Request("POST", "https://x"),
                response=httpx.Response(self.status_code),
            )

    def json(self):
        return self._payload


def test_call_anthropic_returns_text(monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.rewrite.provider_clients.httpx.post",
        lambda *a, **k: _Resp(
            {"model": "claude-haiku-4-5-20251001", "content": [{"type": "text", "text": '{"a":1}'}]}
        ),
    )
    content, model, usage = call_anthropic(
        api_key="k", model="claude-haiku-4-5-20251001", system_prompt="s", user_prompt="u"
    )
    assert content == '{"a":1}'
    assert model == "claude-haiku-4-5-20251001"
    assert usage.total_tokens == 0


def test_call_openai_returns_content(monkeypatch):
    seen = {}

    def _post(url, **kw):
        seen["json"] = kw.get("json")
        return _Resp(
            {
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": '{"b":2}'}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
            }
        )

    monkeypatch.setattr("rewrite_app.rewrite.provider_clients.httpx.post", _post)
    content, model, usage = call_openai(
        api_key="k", model="gpt-4o-mini", system_prompt="s", user_prompt="u"
    )
    assert content == '{"b":2}'
    assert model == "gpt-4o-mini"
    assert usage.total_tokens == 12
    assert "max_tokens" in seen["json"]
    assert "max_completion_tokens" not in seen["json"]


def test_call_openai_gpt5_uses_max_completion_tokens(monkeypatch):
    seen = {}

    def _post(url, **kw):
        seen["json"] = kw.get("json")
        return _Resp(
            {
                "model": "gpt-5-mini",
                "choices": [{"message": {"content": '{"ok":1}'}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )

    monkeypatch.setattr("rewrite_app.rewrite.provider_clients.httpx.post", _post)
    content, model, _usage = call_openai(
        api_key="k",
        model="gpt-5-mini",
        system_prompt="s",
        user_prompt="u",
        reasoning_effort="low",
    )
    assert content == '{"ok":1}'
    assert model == "gpt-5-mini"
    assert seen["json"]["max_completion_tokens"] == 4096
    assert "max_tokens" not in seen["json"]
    assert seen["json"]["reasoning_effort"] == "low"


def test_call_qwen_uses_dashscope_url(monkeypatch):
    seen = {}

    def _post(url, **kw):
        seen["url"] = url
        return _Resp(
            {
                "model": "qwen-plus",
                "choices": [{"message": {"content": '{"q":1}'}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            }
        )

    monkeypatch.setattr("rewrite_app.rewrite.provider_clients.httpx.post", _post)
    content, model, usage = call_qwen(
        api_key="k", model="qwen-plus", system_prompt="s", user_prompt="u"
    )
    assert content == '{"q":1}'
    assert model == "qwen-plus"
    assert usage.total_tokens == 3
    assert "dashscope-intl.aliyuncs.com" in seen["url"]
    assert seen["url"].endswith("/chat/completions")


def test_call_anthropic_raises_on_http_error(monkeypatch):
    def _post(*a, **k):
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        response = httpx.Response(429, request=request, text="rate limit")
        raise httpx.HTTPStatusError("rate", request=request, response=response)

    monkeypatch.setattr("rewrite_app.rewrite.provider_clients.httpx.post", _post)
    import pytest

    with pytest.raises(OpenRouterError) as exc:
        call_anthropic(api_key="k", model="m", system_prompt="s", user_prompt="u")
    assert exc.value.code == "openrouter_rate_limited"
