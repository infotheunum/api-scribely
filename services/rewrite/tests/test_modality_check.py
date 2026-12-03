"""Certainty / modality fidelity — NSA/PQC editorial failures."""

from __future__ import annotations

from rewrite_app.rewrite.hedge_check import check_hedges
from rewrite_app.rewrite.modality_check import (
    check_assumption_as_fact,
    check_disclosure_caveat,
    check_modality_certainty,
    check_modality_upgrade,
    check_private_public_conflation,
)

FORKLOG_LIKE_SOURCE = """
АНБ рекомендовало владельцам систем национальной безопасности ускорить переход
на постквантовую криптографию. Поводом стали открытия разработчиков ИИ.
В заявлениях американских госагентств не прямо не указывалось, о научных
прорывах каких именно ИИ-компаний идет речь.
На вопрос о системах Принс ответил, что следует исходить из риска для всего,
что использует RSA или криптографию на эллиптических кривых.
«Нам не грозит неминуемая катастрофа», — подчеркнул Принс.
30 ноября Anthropic опубликовала четыре научные работы по решеткам. Однако
исследования не касаются шифрования RSA. Загадочная часть — закрытое
раскрытие; вероятно, речь не о статьях о решетках.
"""

BAD_REWRITE = """
2 декабря 2026 года АНБ выпустило предупреждение с требованием срочно ускорить
внедрение постквантовой криптографии. Причиной стали новые научные открытия
ведущих компаний в области ИИ. АНБ обязало владельцев национальных систем
провести инвентаризацию. Глава Cloudflare Мэттью Принс предупредил, что
главную угрозу представляют системы на базе RSA и эллиптической криптографии.
Исследования Anthropic выявили теоретические уязвимости в постквантовых
алгоритмах на математических решетках.
"""

GOOD_REWRITE = """
2 декабря 2026 года АНБ рекомендовало ускорить переход на постквантовую
криптографию после того, как ИИ-компании раскрыли правительству результаты
исследований; какие именно компании и содержание закрытого брифинга власти
не назвали. Мэттью Принс призвал исходить из риска для систем на RSA и ECC,
подчеркнув, что неминуемой катастрофы нет. Публичные работы Anthropic по
решеткам обсуждаются отдельно и не приравниваются к закрытому раскрытию.
"""


def test_modality_upgrade_recommend_to_mandate():
    findings = check_modality_upgrade(
        source_text="АНБ рекомендовало ускорить переход.",
        rewrite_text="АНБ обязало владельцев ускорить переход.",
    )
    assert findings
    assert findings[0]["category"] == "modality_upgrade"
    assert findings[0]["severity"] == "critical"


def test_modality_upgrade_ok_when_soft_kept():
    findings = check_modality_upgrade(
        source_text="The NSA urged operators to accelerate.",
        rewrite_text="АНБ рекомендовало ускорить переход на постквантовые стандарты.",
    )
    assert findings == []


def test_disclosure_caveat_drop():
    findings = check_disclosure_caveat(
        source_text=(
            "Агентства не назвали ИИ-компании. "
            "Private disclosure details remain closed."
        ),
        rewrite_text=(
            "Причиной стали открытия ведущих ИИ-компаний, которые затронули "
            "криптографические системы."
        ),
    )
    assert findings
    assert findings[0]["category"] == "caveat_drop"


def test_disclosure_caveat_kept():
    findings = check_disclosure_caveat(
        source_text="Власти не назвали, какие ИИ-компании сделали disclosure.",
        rewrite_text=(
            "ИИ-компании раскрыли находки правительству, но какие именно "
            "компании власти не назвали."
        ),
    )
    assert findings == []


def test_assumption_as_fact():
    findings = check_assumption_as_fact(
        source_text="Принс: следует исходить из риска для RSA.",
        rewrite_text="Принс предупредил, что главную угрозу представляют системы на базе RSA.",
    )
    assert findings
    assert findings[0]["category"] == "assumption_as_fact"


def test_private_public_conflation():
    findings = check_private_public_conflation(
        source_text=(
            "Власти не назвали компании. Закрытое раскрытие отдельно от "
            "публичных papers Anthropic."
        ),
        rewrite_text=(
            "Причиной стали исследования Anthropic по решеткам после открытий ИИ."
        ),
    )
    assert findings
    assert findings[0]["category"] == "private_public_conflation"


def test_nsa_bad_rewrite_fails_hedges_bundle():
    result = check_hedges(source_text=FORKLOG_LIKE_SOURCE, rewrite_text=BAD_REWRITE)
    assert result["status"] == "critical"
    cats = {f.get("category") for f in result["findings"]}
    assert "modality_upgrade" in cats
    assert "caveat_drop" in cats
    assert "assumption_as_fact" in cats


def test_nsa_good_rewrite_passes_modality():
    findings = check_modality_certainty(
        source_text=FORKLOG_LIKE_SOURCE,
        rewrite_text=GOOD_REWRITE,
    )
    assert findings == []
    result = check_hedges(source_text=FORKLOG_LIKE_SOURCE, rewrite_text=GOOD_REWRITE)
    assert result["status"] == "ok"
