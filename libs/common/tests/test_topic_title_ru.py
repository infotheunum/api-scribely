"""RU active-topic titles: detect + translate helper."""

from __future__ import annotations

from common.topic_title_ru import (
    ensure_ru_topic_title,
    is_predominantly_russian,
    translate_title_to_ru,
)


def test_detect_russian_vs_english():
    assert is_predominantly_russian(
        "Разработчики биткоина подготовят предложения по квантовой защите"
    )
    assert not is_predominantly_russian(
        "Coinbase calls ‘Code Red’ to speed up quantum defenses"
    )
    assert not is_predominantly_russian("")
    # Mixed but mostly Cyrillic
    assert is_predominantly_russian("Nvidia: Хуан признал контрабанду чипов в Китай")


def test_ensure_skips_translate_when_already_ru(monkeypatch):
    called = {"n": 0}

    def boom(_title: str, **_kwargs: object) -> str:
        called["n"] += 1
        raise AssertionError("should not translate")

    monkeypatch.setattr("common.topic_title_ru.translate_title_to_ru", boom)
    out = ensure_ru_topic_title("Федеральная резервная система снизила ставку")
    assert "резервная" in out
    assert called["n"] == 0


def test_ensure_translates_english(monkeypatch):
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: "Coinbase объявил Code Red по квантовой защите",
    )
    out = ensure_ru_topic_title("Coinbase calls Code Red to speed up quantum defenses")
    assert is_predominantly_russian(out)
    assert "Coinbase" in out


def test_ensure_keeps_original_on_translate_failure(monkeypatch):
    def fail(_title: str, **_kwargs: object) -> str:
        raise RuntimeError("no key")

    monkeypatch.setattr("common.topic_title_ru.translate_title_to_ru", fail)
    src = "OpenAI says newer models are getting better at spotting tests"
    assert ensure_ru_topic_title(src) == src


def test_translate_title_posts_openai(monkeypatch):
    class _Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {"message": {"content": "Хуан заявил о контрабанде чипов Nvidia в Китай"}}
                ]
            }

    captured: dict = {}

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        captured["url"] = url
        captured["json"] = json
        captured["auth"] = headers.get("Authorization")
        return _Resp()

    monkeypatch.setattr("common.topic_title_ru.httpx.post", fake_post)
    out = translate_title_to_ru(
        "Nvidia CEO tells Senate chips are smuggled to China",
        api_key="sk-test",
        model="gpt-4.1-mini",
    )
    assert "Китай" in out
    assert captured["url"].endswith("/chat/completions")
    assert captured["auth"] == "Bearer sk-test"
    assert captured["json"]["model"] == "gpt-4.1-mini"
