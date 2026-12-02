from common.seo_review import review_draft_seo, seo_blocking_issues


def test_seo_review_blocks_typo_and_unsupported_number():
    report = review_draft_seo(
        title_ru="Японская FSA назвала блокчейн приоритетом на 2026 год",
        body_ru="Японская FSA назвала адаптацию блокчейна приоритетом на 2026 год.",
        seo_title_ru="Япония приоритизерует блокчейн в 2026 году",
        seo_description_ru="Тем не менее, FSA не раскрыла дополнительные детали.",
        focus_keyphrase_ru="блокчейн",
        title_en="Japan FSA sets blockchain priority for 2026",
        body_en="Japan FSA set blockchain adaptation as a priority for 2026.",
        seo_title_en="Japan FSA sets blockchain priority for 2026",
        seo_description_en="Japan FSA set blockchain adaptation as a priority for 2026.",
        focus_keyphrase_en="blockchain",
    )

    evidence = " ".join(issue["evidence"] for issue in seo_blocking_issues(report))
    assert "приоритизерует" in evidence
    assert "Тем не менее" in evidence


def test_seo_review_warns_for_length_without_blocking():
    report = review_draft_seo(
        title_ru="Биткоин вырос",
        body_ru="Биткоин вырос после публикации данных.",
        seo_title_ru="Биткоин вырос",
        seo_description_ru="Цена выросла.",
        focus_keyphrase_ru="биткоин",
        title_en="Bitcoin rose",
        body_en="Bitcoin rose after the data release.",
        seo_title_en="Bitcoin rose",
        seo_description_en="Price rose.",
        focus_keyphrase_en="bitcoin",
    )

    assert not seo_blocking_issues(report)
    assert any(issue["rule"] == "length" for issue in report["ru"]["issues"])


def test_seo_review_allows_number_from_body_range():
    """`$0,96` in SEO is grounded when body has `$0,94–0,96`."""
    report = review_draft_seo(
        title_ru="Фиксация прибыли по XRP достигла максимума",
        body_ru=(
            "1 декабря 2026 года цена токена оставалась в диапазоне около "
            "$0,94–0,96, при этом краткосрочные держатели фиксировали прибыль."
        ),
        seo_title_ru="XRP: максимум фиксации прибыли за пять недель",
        seo_description_ru=(
            "XRP достиг пятинедельного максимума по прибыльным транзакциям "
            "1 декабря 2026 года при цене около $0,96 на фоне оттока ETF."
        ),
        focus_keyphrase_ru="XRP фиксация",
        title_en="",
        body_en="",
        seo_title_en="",
        seo_description_en="",
        focus_keyphrase_en="",
    )
    assert not any(
        issue.get("rule") == "source-grounding" and "Число" in (issue.get("evidence") or "")
        for issue in report["ru"]["issues"]
    )


def test_seo_review_warns_empty_og_and_bad_slug():
    report = review_draft_seo(
        title_ru="Биткоин обновил максимум на фоне притоков в ETF",
        body_ru="Биткоин обновил максимум на фоне притоков в ETF после публикации данных.",
        seo_title_ru="Биткоин обновил максимум на фоне притоков в ETF рынках",
        seo_description_ru=(
            "Биткоин обновил максимум на фоне притоков в ETF после публикации "
            "данных по рынку и спросу инвесторов на продукт."
        ),
        focus_keyphrase_ru="биткоин",
        og_title_ru="",
        og_description_ru="",
        slug_ru="Биткоин ETF",
        title_en="Bitcoin hit a high on ETF inflows",
        body_en="Bitcoin hit a high on ETF inflows after the data release.",
        seo_title_en="Bitcoin hit a high on ETF inflows this week",
        seo_description_en=(
            "Bitcoin hit a high on ETF inflows after the data release and "
            "stronger demand from institutional buyers in the market."
        ),
        focus_keyphrase_en="bitcoin",
        og_title_en="Bitcoin hit a high on ETF inflows this week",
        og_description_en=(
            "Bitcoin hit a high on ETF inflows after the data release and "
            "stronger demand from institutional buyers in the market."
        ),
        slug_en="bitcoin-etf-high",
    )

    assert not seo_blocking_issues(report)
    ru_rules = {issue["rule"] for issue in report["ru"]["issues"]}
    assert "og-sync" in ru_rules
    assert "slug-format" in ru_rules
