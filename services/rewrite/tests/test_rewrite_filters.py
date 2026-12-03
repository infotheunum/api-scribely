"""Unit tests for deterministic rewrite filters 1–5 (brief examples)."""

from __future__ import annotations

from common.token_usage import TokenUsage
from rewrite_app.rewrite.banned_phrases import find_banned_phrases
from rewrite_app.rewrite.fact_diff import compare_facts
from rewrite_app.rewrite.quote_check import check_quotes
from rewrite_app.rewrite.rewrite_review import run_filters_1_5, run_rewrite_review
from rewrite_app.settings import RewriteSettings


def test_filter_missing_average_price():
    source = "Фонд купил 950 BTC по средней цене $79 670."
    rewrite = "Фонд купил 950 BTC."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    messages = [f["message"] for f in result["missing"]["findings"]]
    assert any("79" in m or "79670" in m.replace(" ", "") for m in messages)
    assert result["missing"]["status"] == "critical"


def test_filter_ignores_tweet_or_article_ids_in_urls():
    source = (
        "Пост на X: https://x.com/user/status/1970123456789012345 сообщает, что фонд купил 100 BTC."
    )
    rewrite = "Фонд купил 100 BTC, сообщил источник в соцсети."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    missing_msgs = " ".join(f["message"] for f in result["missing"]["findings"])
    invented_msgs = " ".join(f["message"] for f in result["invented"]["findings"])
    assert "1970123456789012345" not in missing_msgs
    assert "1970123456789012345" not in invented_msgs
    assert result["missing"]["status"] != "critical"
    assert result["invented"]["status"] != "critical"


def test_filter_plain_integer_id_is_not_critical():
    source = "Статья 1052 описывает запуск продукта."
    rewrite = "Компания запустила продукт."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    # four-digit plain ints still extract, but must not block as critical money/crypto.
    critical = [f for f in result["missing"]["findings"] if f["severity"] == "critical"]
    assert not any("1052" in f["message"] for f in critical)


def test_filter_month_only_not_required_missing():
    """Bare month («September» / «May») is colour, not a must-keep date."""
    source = "Сделка обсуждалась в September на конференции."
    rewrite = "Сделка обсуждалась на конференции."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    month_missing = [f for f in result["missing"]["findings"] if "дата" in f["message"]]
    assert month_missing == []


def test_filter_nsa_and_prince_covered_in_ru_rewrite():
    """RU АНБ / Мэттью Принс must cover EN who-facts (no false missing)."""
    source = (
        "The U.S. National Security Agency (NSA) urged a faster post-quantum shift. "
        "Matthew Prince, CEO of Cloudflare, warned about RSA risks. "
        "Research published by Glassnode in May found that around 6 million Bitcoin "
        "(30.2% of the circulating supply) could be vulnerable."
    )
    rewrite = (
        "Национальное агентство безопасности США (АНБ) призвало ускорить переход. "
        "Глава Cloudflare Мэттью Принс предупредил о рисках для RSA и эллиптической "
        "криптографии."
    )
    facts = (
        "- [who] The U.S. National Security Agency (NSA)\n"
        "- [who] Matthew Prince, CEO of Cloudflare\n"
        "- [who] The NSA, Cybersecurity and Infrastructure Security Agency (CISA), "
        "and the Office of the National Cyber Director\n"
        "- [when] December 2, 2026\n"
        "- [number] 30.2%\n"
        "- [quote] Research published by Glassnode in May found that around "
        "6 million Bitcoin (30.2% of the circulating supply)\n"
    )
    required = facts
    result = compare_facts(
        source_text=source,
        rewrite_text=rewrite,
        facts_text=facts,
        required_text=required,
    )
    missing_msgs = [f["message"] for f in result["missing"]["findings"]]
    assert not any("Matthew Prince" in m for m in missing_msgs)
    assert not any("National Security Agency" in m for m in missing_msgs)
    assert not any("The NSA" in m for m in missing_msgs)
    assert not any("дата" in m and "May" in m for m in missing_msgs)
    assert not any("6 million" in m for m in missing_msgs)
    # Explicit [number] 30.2% still required when absent from rewrite.
    assert any("30.2%" in m for m in missing_msgs)


def test_filter_title_case_headline_noise_not_invented_name():
    source = "Company announced a token sale after restructuring."
    rewrite = "Why Did Token Sale Spins Out Months After Restructuring"
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    invented_names = [
        f
        for f in result["invented"]["findings"]
        if "имени" in f["message"] or "нет в источнике" in f["message"]
    ]
    noise = ("Why Did", "Token Sale", "Spins Out", "Months After")
    # Title-case headline fragments must not look like person/org inventions.
    assert not any(any(tok in f.get("rewrite_span", "") for tok in noise) for f in invented_names)


def test_filter_missing_only_checks_required_facts_not_full_cluster():
    """Multi-article clusters list many figures; rewrite must keep required ones."""
    source = (
        "Fund bought 100 BTC. Separately markets saw $17.2 billion flows, "
        "$71 billion AUM, 847,666 BTC held elsewhere, and a $13.7 billion deal."
    )
    required = "- [number] 100 BTC\n- [who] Fund\n- [essence] Fund bought bitcoin"
    rewrite = "Fund bought 100 BTC, according to the report."
    result = compare_facts(
        source_text=source,
        rewrite_text=rewrite,
        required_text=required,
    )
    missing_msgs = " ".join(f["message"] for f in result["missing"]["findings"])
    assert "17.2" not in missing_msgs
    assert "71" not in missing_msgs
    assert "847" not in missing_msgs
    assert result["missing"]["status"] != "critical"


def test_filter_missing_still_blocks_when_required_money_absent():
    source = "Fund bought 100 BTC at $79 670 average."
    required = "- [number] $79 670\n- [number] 100 BTC"
    rewrite = "Fund bought 100 BTC."
    result = compare_facts(
        source_text=source,
        rewrite_text=rewrite,
        required_text=required,
    )
    assert result["missing"]["status"] == "critical"
    assert any("79" in f["message"] for f in result["missing"]["findings"])


def test_filter_60k_equals_60000_not_distortion():
    source = "Bitcoin traded between $60k and $80k."
    rewrite = "Bitcoin traded between $60 000 and $80 000."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert result["distorted"]["findings"] == []
    assert result["missing"]["status"] != "critical"


def test_filter_chart_jargon_not_missing_name():
    source = "Traders watched an Accumulation Pattern near support."
    rewrite = "Traders watched buying near support."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any("Accumulation Pattern" in f["message"] for f in result["missing"]["findings"])


def test_filter_fuzzy_translit_name_not_missing():
    """Cathie Wood ↔ Кэти Вуд should count as covered without exact string match."""
    source = "Cathie Wood said tokenization opens a path for investors."
    rewrite = "Кэти Вуд заявила, что токенизация открывает путь для инвесторов."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any("Cathie Wood" in f["message"] for f in result["missing"]["findings"])
    assert not any("Кэти Вуд" in f.get("rewrite_span", "") for f in result["invented"]["findings"])


def test_filter_fluff_rewrite_low_entity_coverage():
    """Topic-only prose without source figures/names must fail coverage floor."""
    source = (
        "Uniswap processed $82.8 million in tokenized stocks, holding a 73% share "
        "on Robinhood Chain. Sam Altman spoke at DevDay about Spaces."
    )
    rewrite = (
        "Токенизация продолжает трансформировать традиционные финансовые системы, "
        "открывая новые возможности для участников рынка и меняя инфраструктуру."
    )
    facts = (
        "- [who] Sam Altman\n"
        "- [number] $82.8 million\n"
        "- [number] 73%\n"
    )
    result = compare_facts(source_text=source, rewrite_text=rewrite, facts_text=facts)
    assert result["missing"]["status"] == "critical"
    assert result["missing"]["entity_coverage_pct"] < 35
    assert any(f.get("category") == "entity_coverage" for f in result["missing"]["findings"])


def test_filter_invented_translated_name_is_warning_not_blocker():
    source = "Rect Capital announced a sale."
    rewrite = "Ректа Капитала объявила о продаже."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    critical = [
        f
        for f in result["invented"]["findings"]
        if f["severity"] == "critical" and "Ректа" in f.get("rewrite_span", "")
    ]
    assert critical == []
    assert result["invented"]["status"] != "critical"


def test_filter_invented_share_sale_amount():
    source = "Компания объявила о новой стратегии."
    rewrite = "Компания провела продажу акций на $80,1 млн."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    invented = result["invented"]["findings"]
    assert invented
    assert all(f["severity"] == "critical" for f in invented)
    assert any("80" in f["rewrite_span"] for f in invented)


def test_filter_distorted_magnitude():
    source = "Цена биткоина достигла $85 000."
    rewrite = "Цена биткоина достигла $85 000 000."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert result["distorted"]["findings"]
    assert result["distorted"]["status"] == "critical"


def test_filter_market_word_not_missing_month_date():
    from rewrite_app.rewrite.fact_diff import extract_dates

    source = "Prediction markets also show elevated odds of a drop below $0.90."
    assert not any(
        (hit.raw or "").lower() in {"mar", "dec", "market"}
        or (hit.month == 3 and hit.day is None and hit.year is None)
        for hit in extract_dates(source)
    )


def test_filter_day_of_month_not_distorted_to_aum():
    """«December 1» day must not pair with «$1.07 billion» as magnitude FP."""
    source = (
        "Santiment reported on December 1, 2026 a five-week high. "
        "Combined net assets stand near $1.07 billion."
    )
    rewrite = (
        "1 декабря 2026 года Santiment отметила пятинедельный максимум. "
        "Совокупные активы составили около $1,07 млрд."
    )
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any(
        f["source_span"] == "1" and "$1" in (f.get("rewrite_span") or "")
        for f in result["distorted"]["findings"]
    )


def test_filter_tweet_id_noise_not_distorted_to_price():
    source = (
        "Nearly three times more XRP moved in profit. "
        "Support near $0.80 remains in focus. Ref 884580."
    )
    rewrite = (
        "Почти втрое больше XRP перемещалось с прибылью. "
        "Поддержка около $0,80 остаётся в фокусе."
    )
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any(
        "884580" in (f.get("source_span") or "") for f in result["distorted"]["findings"]
    )


def test_filter_million_to_billion_magnitude():
    source = "Revenue reached $14.09 million last quarter."
    rewrite = "Выручка достигла $14,09 млрд в прошлом квартале."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert result["distorted"]["status"] == "critical"
    assert any("искажена цифра" in f["message"] for f in result["distorted"]["findings"])


def test_filter_attached_billion_matches_ru_milliard():
    """$13B / $13 billion must match «$13 млрд», not go missing after $13 truncation."""
    from rewrite_app.rewrite.fact_diff import extract_numbers

    hits = extract_numbers("Amazon prices $13B of 0.75% convertible notes")
    billion = next(h for h in hits if h.value == 13_000_000_000)
    assert "13" in billion.raw and billion.kind == "money"

    source = "Amazon prices $13B of 0.75% convertible notes due 2030."
    rewrite = (
        "Amazon разместила конвертируемые облигации на сумму $13 млрд "
        "с купонной ставкой 0,75% и сроком погашения в 2030 году."
    )
    facts = (
        "- [number] 13B\n"
        "- [number] 0.75%\n"
        "- [essence] Amazon prices $13 billion of 0.75% convertible notes due in 2030"
    )
    result = compare_facts(source_text=source, rewrite_text=rewrite, facts_text=facts)
    assert not any(
        "13" in (f.get("source_span") or "") or "billion" in (f.get("source_span") or "")
        for f in result["missing"]["findings"]
    )
    assert not any("искажена цифра" in f["message"] for f in result["distorted"]["findings"])


def test_filter_arabic_thousand_matches_ru_thousands():
    """«60 ألف» must equal «60 000» / «60 тыс», not flag magnitude distortion."""
    source = (
        "تذبذب سعر بتكوين حول مستوى 60 ألف دولار، "
        "لتسجل أدنى مستوى عند 59484 دولاراً، بما يصل إلى 1.4%."
    )
    rewrite = (
        "Цена биткоина колеблется около 60 000 долларов, "
        "минимум 59 484 доллара (−1,4%). Дженсена Хуана и Дин Чин."
    )
    facts = "- [number] 60000\n- [number] 1.4\n- [number] 59484\n- [who] دين تشين"
    result = compare_facts(source_text=source, rewrite_text=rewrite, facts_text=facts)
    assert not any("60" in (f.get("source_span") or "") for f in result["distorted"]["findings"])
    assert not any("دين" in (f.get("source_span") or "") for f in result["missing"]["findings"])
    assert not any(
        "Дженсена" in (f.get("rewrite_span") or "") or "Дин" in (f.get("rewrite_span") or "")
        for f in result["invented"]["findings"]
    )


def test_filter_missing_names_only_from_who_not_body_noise():
    """Title-Case segments / collective roles must not become critical missing."""
    avex = compare_facts(
        source_text=(
            "Merchandise revenue in Avex's Music Business segment jumped 65.7% YoY, "
            "while its Anime & Visual Content segment grew revenues 47.7%."
        ),
        rewrite_text=(
            "Сегмент музыкального бизнеса Avex увеличил выручку от товаров на 65,7%. "
            "Сегмент Anime & Visual Content расширил доходы на 47,7%."
        ),
        facts_text=(
            "- [who] Japan’s Avex\n"
            "- [what] Merchandise revenue in Avex's Music Business segment jumped 65.7% YoY"
        ),
    )
    assert not any("Music Business" in f["message"] for f in avex["missing"]["findings"])
    # Who head «Japan's Avex» / Avex covered by rewrite token Avex.
    assert not any(
        "Avex" in f["message"] and "пропало имя" in f["message"]
        for f in avex["missing"]["findings"]
    )

    fed = compare_facts(
        source_text=(
            "Economists see higher Fed terminal rate risk, market prices in 2026 hikes. "
            "Higher Fed terminal rates could tighten financial conditions."
        ),
        rewrite_text="Экономисты отмечают риск повышения конечной ставки ФРС в 2026 году.",
        facts_text="- [who] Economists\n- [when] 2026",
    )
    assert not any("Economists" in f["message"] for f in fed["missing"]["findings"])
    assert not any("Higher Fed" in f["message"] for f in fed["missing"]["findings"])


def test_filter_money_million_ru_variants_match():
    source = (
        "The fund raised $12.70 million and separately booked $236.8 million, "
        "while 60 million users signed up."
    )
    rewrite = (
        "Фонд привлек $12,70 миллиона и отдельно зафиксировал $236,8 млн, "
        "при этом более 60 миллионов пользователей зарегистрировались."
    )
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    missing_money = [
        f
        for f in result["missing"]["findings"]
        if f["severity"] == "critical" and "цифра" in f["message"]
    ]
    assert missing_money == []
    assert not any("искажена цифра" in f["message"] for f in result["distorted"]["findings"])


def test_filter_truncated_money_without_suffix_matches():
    source = "Deal size was $236.8 million according to filings."
    rewrite = "Размер сделки составил $236,8 по данным отчетности."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any("236" in f["message"] for f in result["missing"]["findings"])
    assert not any("искажена цифра" in f["message"] for f in result["distorted"]["findings"])


def test_filter_plain_vs_percent_same_value_matches():
    source = "The indicator printed 971 on the chart."
    rewrite = "Индикатор показал 971% на графике."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any("971" in f["message"] for f in result["missing"]["findings"])
    assert not any("971" in f.get("rewrite_span", "") for f in result["invented"]["findings"])


def test_filter_month_covered_by_day_month():
    source = "The deal was discussed in September at the conference."
    rewrite = "Сделка обсуждалась 28 сентября на конференции."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    critical_dates = [
        f
        for f in result["missing"]["findings"]
        if "дата" in f["message"] and f["severity"] == "critical"
    ]
    assert critical_dates == []
    assert not any("September" in f["message"] for f in result["missing"]["findings"])


def test_filter_year_add_ok_when_year_in_source_corpus():
    source = "In 2026 the deal closed in May after talks."
    rewrite = "Сделка закрылась в мае 2026 после переговоров."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any("дата" in f["message"] for f in result["distorted"]["findings"])
    assert not any(
        f.get("category") == "invented_year" or f.get("rewrite_span") == "2026"
        for f in result["invented"]["findings"]
        if "2026" in (f.get("rewrite_span") or "")
    )


def test_filter_invented_year_not_in_source():
    source = "Сделка закрылась в мае."
    rewrite = "Сделка закрылась в мае 2023."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    invented = result["invented"]["findings"]
    assert any("2023" in (f.get("rewrite_span") or f["message"]) for f in invented)
    assert result["invented"]["status"] == "critical"


def test_filter_direction_overbought_oversold():
    source = "The asset looks overbought after the rally."
    rewrite_en = "The asset looks oversold after the rally."
    result = compare_facts(source_text=source, rewrite_text=rewrite_en)
    assert result["distorted"]["status"] == "critical"
    assert any(f.get("category") == "direction" for f in result["distorted"]["findings"])


def test_filter_direction_ru_pair():
    source = "Индикатор показывает перекупленность рынка."
    rewrite = "Индикатор показывает перепроданность рынка."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert result["distorted"]["status"] == "critical"
    assert any("инверсия" in f["message"] for f in result["distorted"]["findings"])


def test_filter_place_alias_middle_east_not_invented():
    source = "Flows into the Middle East slowed this week."
    rewrite = "Потоки на Ближний Восток замедлились на этой неделе."
    result = compare_facts(source_text=source, rewrite_text=rewrite)
    assert not any(
        "Ближний Восток" in f.get("rewrite_span", "") for f in result["invented"]["findings"]
    )


def test_filter_bilingual_quote_not_critical():
    source = 'The CEO said: "We will expand infrastructure spending by 40 percent."'
    rewrite = "Гендиректор заявил: «Мы увеличим расходы на инфраструктуру на 40 процентов»."
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    critical = [f for f in result["findings"] if f["severity"] == "critical"]
    assert critical == []
    assert any(f.get("category") == "bilingual_quote" for f in result["findings"])


def test_filter_title_inside_quote_not_inflation():
    source = 'Analyst said: "Every founder dreams of this."'
    rewrite = "Аналитик сказал: «Каждый founder мечтает об этом»."
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    assert not any("должность" in f["message"] for f in result["findings"])


def test_filter_invented_quote():
    source = "Аналитик отметил рост объёмов торгов."
    rewrite = "Аналитик заявил: «Рынок обречён на крах в ближайшие дни»."
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any("придумана" in f["message"] for f in result["findings"])


def test_filter_distorted_quote_partial_rewrite():
    source = "Директор сказал: «Мы увеличим инвестиции в инфраструктуру на 40 процентов»."
    rewrite = "Директор сказал: «Мы увеличим расходы на маркетинг в следующем квартале»."
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any(
        "искажена" in f["message"] or "придумана" in f["message"] for f in result["findings"]
    )


def test_filter_quote_missing_author():
    source = "«Мы готовы к запуску», — сказал Иванов."
    rewrite = "«Мы готовы к запуску»."
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    assert any("нет автора" in f["message"] for f in result["findings"])


def test_banned_phrase_outside_quotes():
    rewrite = "Это потенциальная точка входа для покупки."
    result = find_banned_phrases(rewrite)
    assert result["findings"]
    assert any(f.get("category") == "investment" for f in result["findings"])
    assert result["status"] == "critical"


def test_banned_phrase_ignored_inside_quotes():
    rewrite = "Спикер сказал: «Это потенциальная точка входа»."
    result = find_banned_phrases(rewrite)
    assert result["findings"] == []


def test_bureaucracy_phrase_no_longer_flagged():
    rewrite = "Таким образом рынок вырос в рамках сделки."
    result = find_banned_phrases(rewrite)
    spans = [f["rewrite_span"].casefold() for f in result["findings"]]
    assert not any("таким образом" in s or "в рамках" in s for s in spans)


def test_political_phrase_is_warning():
    rewrite = "Рост связан с глобальным изменением климата и геополитической напряжённостью."
    result = find_banned_phrases(rewrite)
    political = [f for f in result["findings"] if f.get("category") == "political"]
    assert political
    assert all(f["severity"] == "warning" for f in political)
    assert result["status"] != "critical" or any(
        f.get("category") == "investment" for f in result["findings"]
    )


def test_evaluation_phrase_is_warning():
    rewrite = "Это значительный шаг, который открывает новые горизонты для рынка."
    result = find_banned_phrases(rewrite)
    evaluation = [f for f in result["findings"] if f.get("category") == "evaluation"]
    assert evaluation
    assert all(f["severity"] == "warning" for f in evaluation)
    assert result["status"] != "critical"


def test_get_banned_phrases_merges_code_defaults_over_stale_db(clean_db):
    """Old AppSetting (5 invest phrases) must still pick up new code defaults."""
    from rewrite_app.rewrite.banned_phrases import (
        DEFAULT_BANNED_PHRASES,
        get_banned_phrases,
        set_banned_phrases,
    )

    set_banned_phrases(
        clean_db,
        [
            {"phrase": "следите", "category": "investment"},
            {"phrase": "стоит купить", "category": "investment"},
        ],
    )
    merged = get_banned_phrases(clean_db)
    phrases = {p["phrase"].casefold() for p in merged}
    assert "следите" in phrases
    assert "точка входа" in phrases
    assert "добиться прорыва" in phrases
    assert len(merged) >= len(DEFAULT_BANNED_PHRASES)


def test_investment_phrase_entry_point_flagged():
    rewrite = "Это потенциальная точка входа для покупки токена."
    result = find_banned_phrases(rewrite)
    invest = [f for f in result["findings"] if f.get("category") == "investment"]
    assert invest
    assert all(f["severity"] == "critical" for f in invest)
    assert result["status"] == "critical"


def test_run_filters_1_5_summary_blocked_on_invention():
    filters = run_filters_1_5(
        source_text="Компания объявила о планах.",
        rewrite_text="Компания продала акции на $80,1 млн.",
    )
    assert filters["invented"]["status"] == "critical"


def test_run_rewrite_review_merges_deterministic_and_semantic(clean_db, monkeypatch):
    monkeypatch.setattr(
        "rewrite_app.rewrite.quality_gate.call_with_rotation",
        lambda *args, **kwargs: (
            '{"approved": true, "issues": [], "semantic_findings": [], '
            '"language_issues": [], "editorial_review_flags": [], "blocking_issues": []}',
            "openai",
            "editor",
            TokenUsage(1, 1, 2),
        ),
    )

    approved, issues, report, *_ = run_rewrite_review(
        clean_db,
        RewriteSettings(),
        sources_text="Фонд купил 950 BTC по $79 670.",
        facts_text="",
        required_facts_text="",
        rewritten_text="Фонд купил 950 BTC.",
        rewrite_plain_text="Фонд купил 950 BTC.",
        translate_sources=False,
    )

    assert "filters" in report
    assert "summary" in report
    assert report["summary"]["verdict"] in {"blocked", "needs_attention", "publishable"}
    # Missing average price should surface in fact_checks for legacy UI.
    assert any(c["status"] == "упущен" for c in report["fact_checks"])
    # Missing money figure is critical → gate fails.
    assert approved is False
    assert issues
    # Do not spend semantic LLM tokens when filters 1–5 already block.
    assert report["filters"]["semantic"].get("status") == "skipped"
