from __future__ import annotations

from rewrite_app.rewrite.financial_glossary import (
    find_glossary_confusions,
    glossary_prompt_block,
)
from rewrite_app.rewrite.hedge_check import check_hedges, check_opinion_attribution
from rewrite_app.rewrite.quote_check import check_impersonal_attribution, check_quotes


def test_glossary_flags_custody_reborn_as_aum():
    source = "BlackRock reported $10.2bn in bitcoin assets under custody last quarter."
    rewrite = "BlackRock reported $10.2bn in bitcoin assets under management last quarter."
    result = find_glossary_confusions(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any("custody ≠ AUM" in f["message"] for f in result["findings"])


def test_glossary_ok_when_rewrite_keeps_custody_marker():
    source = "Firm holds $5bn assets under custody."
    rewrite = "The firm keeps $5bn in assets under custody with its partners."
    result = find_glossary_confusions(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "ok"


def test_glossary_open_interest_vs_volume():
    source = "Bitcoin open interest rose to $28bn on derivatives venues."
    rewrite = "Объём торгов биткоина вырос до $28bn на деривативных площадках."
    result = find_glossary_confusions(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"


def test_hedge_drop_on_preliminary_figure():
    source = "По предварительным данным приток составил $950 млн за неделю."
    rewrite = "Приток составил $950 млн за неделю."
    result = check_hedges(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any(f.get("category") == "hedge_drop" for f in result["findings"])


def test_hedge_kept_is_ok():
    source = "Preliminary inflows reached $950 million."
    rewrite = "Preliminary inflows reached $950 million, according to the fund."
    result = check_hedges(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "ok"


def test_impersonal_experts_invented():
    source = "Jane Smith, head of research at Acme, said demand is rising."
    rewrite = "Эксперты считают, что спрос растет на фоне притоков."
    findings = check_impersonal_attribution(source_text=source, rewrite_text=rewrite)
    assert findings
    assert findings[0]["category"] == "impersonal_attribution"


def test_impersonal_allowed_when_source_has_same_voice():
    source = "Analysts say demand may cool next quarter."
    rewrite = "Analysts say demand may cool as rates stay high."
    findings = check_impersonal_attribution(source_text=source, rewrite_text=rewrite)
    assert findings == []


def test_check_quotes_includes_impersonal_finding():
    source = "CEO Ann Lee announced the soft launch."
    rewrite = 'Experts say "the product is ready" for users.'
    result = check_quotes(source_text=source, rewrite_text=rewrite)
    assert any(f.get("category") == "impersonal_attribution" for f in result["findings"])


def test_glossary_prompt_block_lists_pairs():
    block = glossary_prompt_block()
    assert "custody ≠ AUM" in block
    assert "open interest ≠ оборот" in block
    assert "revenue ≠ доходы" in block
    assert "commitments ≠ долг" in block


def test_glossary_revenue_not_dohody():
    source = "Anthropic must double revenue every year for five years, Hanke said."
    rewrite = "Anthropic необходимо ежегодно удваивать доходы в течение пяти лет."
    result = find_glossary_confusions(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any("revenue ≠ доходы" in f["message"] for f in result["findings"])


def test_glossary_commitments_not_company_debt():
    source = (
        "Anthropic disclosed $900.9 billion of contractual commitments "
        "tied to compute and infrastructure."
    )
    rewrite = "Долг компании Anthropic составляет $900,9 млрд."
    result = find_glossary_confusions(source_text=source, rewrite_text=rewrite)
    assert result["status"] == "critical"
    assert any("commitments ≠ долг" in f["message"] for f in result["findings"])


def test_opinion_bare_claim_needs_attribution():
    source = "Economist Steve Hanke warns Anthropic faces huge trouble under this scenario."
    rewrite = (
        "Anthropic необходимо ежегодно удваивать выручку в течение пяти лет, "
        "иначе отрасль столкнется с проблемами."
    )
    findings = check_opinion_attribution(source_text=source, rewrite_text=rewrite)
    assert findings
    assert findings[0]["category"] == "opinion_bare"


def test_opinion_claim_ok_with_attribution():
    source = "Economist Steve Hanke warns Anthropic faces huge trouble under this scenario."
    rewrite = (
        "По мнению экономиста Стива Ханке, Anthropic необходимо ежегодно "
        "удваивать выручку в течение пяти лет."
    )
    assert check_opinion_attribution(source_text=source, rewrite_text=rewrite) == []
