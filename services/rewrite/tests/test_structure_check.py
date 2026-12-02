from __future__ import annotations

from rewrite_app.rewrite.structure_check import check_structure
from rewrite_app.rewrite.title_lead import check_lead_has_figure, check_title_lead


def test_structure_warns_on_monolith():
    body = "слово " * 200  # ~1200 chars, one paragraph
    result = check_structure(body=body, locale="ru")
    assert result["status"] == "warning"
    assert any(f["category"] == "structure_monolith" for f in result["findings"])


def test_structure_ok_for_short_multi_paragraph():
    body = "Первый.\n\nВторой.\n\nТретий."
    assert check_structure(body=body)["status"] == "ok"


def test_lead_missing_figure_when_source_has_money():
    findings = check_lead_has_figure(
        body="Компания объявила о сделке без деталей.",
        source_text="Fund bought 950 BTC at $79 670.",
        locale="ru",
    )
    assert findings
    assert findings[0]["category"] == "lead_missing_figure"


def test_lead_ok_when_digit_present():
    findings = check_lead_has_figure(
        body="Фонд купил 950 BTC на фоне притоков.",
        source_text="Fund bought 950 BTC at $79 670.",
    )
    assert findings == []


def test_title_lead_includes_missing_figure_warning():
    result = check_title_lead(
        title="Сделка закрыта",
        body="Стороны завершили переговоры без оглашения суммы.",
        source_text="Deal closed at $1,600 million valuation.",
        locale="ru",
    )
    assert any(f["category"] == "lead_missing_figure" for f in result["findings"])
