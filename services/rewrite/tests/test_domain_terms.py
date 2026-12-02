from rewrite_app.rewrite.banned_phrases import DEFAULT_BANNED_PHRASES, find_banned_phrases
from rewrite_app.rewrite.domain_terms import check_domain_terms
from rewrite_app.rewrite.rewrite_review import run_filters_1_5


def test_pq_pai_inverted_is_critical():
    source = "Ethereum Foundation launched the PQAI (Post-Quantum, Post-AI) program."
    rewrite = (
        "Фонд готовит сеть к будущему без ИИ и квантовых вычислений "
        "в рамках программы модернизации."
    )
    result = check_domain_terms(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any(f.get("category") == "pq_pai_inverted" for f in result["findings"])


def test_correct_pq_wording_is_clean():
    source = "Post-quantum and post-AI threats are a protocol priority."
    rewrite = (
        "Ethereum Foundation готовит сеть к криптографическим угрозам, "
        "связанным с развитием ИИ и квантовых вычислений."
    )
    result = check_domain_terms(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "ok"
    assert result["findings"] == []


def test_hash_sig_oversimplified_warns():
    source = "Validators will move to hash-based signatures."
    rewrite = "Валидаторы перейдут на более безопасные методы хеширования данных."
    result = check_domain_terms(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "warning"
    assert any(f.get("category") == "hash_sig_oversimplified" for f in result["findings"])


def test_domain_terms_wired_into_filters():
    source = "The post-quantum roadmap was published in November."
    rewrite = "Подготовка сети к будущему без квантовых компьютеров уже началась."
    filters = run_filters_1_5(source_text=source, rewrite_text=rewrite)
    assert "domain_terms" in filters
    assert filters["domain_terms"]["status"] == "critical"


def test_banned_defaults_include_breakthroughs_and_connectives():
    phrases = {item["phrase"].casefold() for item in DEFAULT_BANNED_PHRASES}
    assert "breakthroughs" in phrases
    assert "в завершение" in phrases
    assert "в заключение" in phrases

    banned = find_banned_phrases(
        "В завершение, 30 ноября вышли математические breakthroughs."
    )
    assert banned["status"] == "warning"
    cats = {f.get("category") for f in banned["findings"]}
    assert "bad_translation" in cats
    assert "evaluation" in cats
