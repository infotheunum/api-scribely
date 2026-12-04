"""RU active-topic titles: detect + translate helper."""

from __future__ import annotations

from common.topic_title_ru import (
    cache_stats,
    clear_title_cache,
    ensure_ru_topic_title,
    is_predominantly_russian,
    translate_title_to_ru,
)


def setup_function() -> None:
    clear_title_cache()


def test_detect_russian_vs_english():
    assert is_predominantly_russian(
        "Разработчики биткоина подготовят предложения по квантовой защите"
    )
    assert not is_predominantly_russian("Coinbase calls ‘Code Red’ to speed up quantum defenses")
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


def test_ensure_translates_german(monkeypatch):
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda title, **_k: "DAX снижается на открытии — в фокусе данные по занятости в США",
    )
    out = ensure_ru_topic_title(
        "Dax aktuell: Dax verliert zu Handelsbeginn – US-Jobdaten im Fokus"
    )
    assert is_predominantly_russian(out)
    assert "DAX" in out or "снижается" in out


def test_ensure_reuses_memory_cache(monkeypatch):
    calls = {"n": 0}

    def once(title: str, **_k: object) -> str:
        calls["n"] += 1
        return "Федеральный резерв снизил ставку"

    monkeypatch.setattr("common.topic_title_ru.translate_title_to_ru", once)
    src = "Fed cuts rates amid soft inflation data"
    assert is_predominantly_russian(ensure_ru_topic_title(src))
    assert is_predominantly_russian(ensure_ru_topic_title(src))
    assert calls["n"] == 1
    assert cache_stats()["hit"] >= 1


def test_ensure_reuses_prior_ru_without_llm(monkeypatch):
    called = {"n": 0}

    def boom(_title: str, **_kwargs: object) -> str:
        called["n"] += 1
        raise AssertionError("should not translate when reuse_ru given")

    monkeypatch.setattr("common.topic_title_ru.translate_title_to_ru", boom)
    out = ensure_ru_topic_title(
        "Apple delays Vision Pro 2 launch",
        reuse_ru="Apple отложила запуск Vision Pro 2",
    )
    assert out == "Apple отложила запуск Vision Pro 2"
    assert called["n"] == 0
    # Same EN title later hits memory cache seeded by reuse.
    assert ensure_ru_topic_title("Apple delays Vision Pro 2 launch") == out


def test_ensure_keeps_original_on_translate_failure(monkeypatch):
    def fail(_title: str, **_kwargs: object) -> str:
        raise RuntimeError("no key")

    monkeypatch.setattr("common.topic_title_ru.translate_title_to_ru", fail)
    monkeypatch.setattr("common.topic_title_ru.translate_title_via_rewrite", fail)
    src = "OpenAI says newer models are getting better at spotting tests"
    assert ensure_ru_topic_title(src) == src


def test_ensure_falls_back_to_rewrite_grpc(monkeypatch):
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_to_ru",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("no local key")),
    )
    monkeypatch.setattr(
        "common.topic_title_ru.translate_title_via_rewrite",
        lambda title, **_k: "DAX снижается на открытии торгов",
    )
    out = ensure_ru_topic_title(
        "Dax aktuell: Dax verliert zu Handelsbeginn – US-Jobdaten im Fokus"
    )
    assert is_predominantly_russian(out)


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
        source_lang="en",
    )
    assert "Китай" in out
    assert captured["url"].endswith("/chat/completions")
    assert captured["auth"] == "Bearer sk-test"
    assert captured["json"]["model"] == "gpt-4.1-mini"
    user = captured["json"]["messages"][1]["content"]
    assert "Source language: en" in user


def test_translate_title_includes_german_source_lang(monkeypatch):
    class _Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "DAX снижается на открытии — "
                                "в фокусе данные по занятости в США"
                            )
                        }
                    }
                ]
            }

    captured: dict = {}

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        captured["json"] = json
        return _Resp()

    monkeypatch.setattr("common.topic_title_ru.httpx.post", fake_post)
    out = translate_title_to_ru(
        "Dax aktuell: Dax verliert zu Handelsbeginn – US-Jobdaten im Fokus",
        api_key="sk-test",
        source_lang="de",
    )
    assert is_predominantly_russian(out)
    assert "Source language: de" in captured["json"]["messages"][1]["content"]


def test_translate_title_falls_back_to_qwen(monkeypatch):
    class _Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"choices": [{"message": {"content": "Биткоин снова ниже $50 000"}}]}

    urls: list[str] = []

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        urls.append(url)
        if "openai.com" in url:
            raise httpx.HTTPError("openai down")
        return _Resp()

    import httpx

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("QWEN_API_KEY", "sk-qwen")
    monkeypatch.setattr("common.topic_title_ru.httpx.post", fake_post)
    out = translate_title_to_ru("Bitcoin slides again toward $50,000")
    assert "Биткоин" in out
    assert any("dashscope" in u or "compatible-mode" in u for u in urls)
