from __future__ import annotations

from db.enums import PromptVersionStatus
from db.models import PromptVersion
from rewrite_app.prompt.seed import seed
from rewrite_app.prompt.style_guide import (
    COMPACT_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    V15_FIDELITY_APPENDIX,
    V16_EDITORIAL_STYLE_APPENDIX,
    V17_READABILITY_APPENDIX,
    V18_RU_EDITORIAL_PRECISION_APPENDIX,
    V19_FACTUAL_COVERAGE_APPENDIX,
    V27_EDITORIAL_SESSION_APPENDIX,
    V28_TITLE_LEAD_APPENDIX,
    V29_AUDIT_FIDELITY_APPENDIX,
    V30_GLOSSARY_ATTRIBUTION_APPENDIX,
    V31_STRUCTURE_SEO_APPENDIX,
    V32_DOMAIN_TERMS_APPENDIX,
)
from rewrite_app.prompt.versions import (
    PROMPT_V14_NOTES,
    PROMPT_V15_NOTES,
    PROMPT_V16_NOTES,
    PROMPT_V17_NOTES,
    PROMPT_V18_NOTES,
    PROMPT_V19_NOTES,
    PROMPT_V27_NOTES,
    PROMPT_V28_NOTES,
    PROMPT_V29_NOTES,
    PROMPT_V30_NOTES,
    PROMPT_V31_NOTES,
    PROMPT_V32_NOTES,
    PROMPT_V42_NOTES,
    PROMPT_V43_NOTES,
    PROMPT_V44_NOTES,
    PROMPT_V45_NOTES,
    PROMPT_V46_NOTES,
    PROMPT_V47_NOTES,
    create_v15_from_active,
    create_v16_from_active,
    create_v17_from_active,
    create_v18_from_active,
    create_v19_from_active,
    create_v27_from_active,
    create_v28_from_active,
    create_v29_from_active,
    create_v30_from_active,
    create_v31_from_active,
    create_v32_from_active,
    create_v42_compact_from_active,
    create_v43_compact_from_active,
    create_v44_compact_from_active,
    create_v45_compact_from_active,
    create_v46_compact_from_active,
    create_v47_compact_from_active,
    get_active_prompt_version,
)


def test_fresh_db_bootstraps_v14(clean_db):
    version = get_active_prompt_version(clean_db)
    assert version.status == PromptVersionStatus.ACTIVE
    assert version.notes == PROMPT_V14_NOTES
    assert "ВЕРНОСТЬ ФАКТАМ" in version.template
    assert "НЕЙТРАЛЬНОСТЬ" in version.template
    assert "АТРИБУЦИЯ И ССЫЛКИ" in version.template
    assert "Не используй тире как связку мыслей" in version.template
    assert "англицизмы русскими эквивалентами" in version.template
    assert "максимум на ДВА" in version.template
    assert "транзакция" in version.template
    assert "КАРТА ПРИВЯЗОК" in version.template
    assert "не равно «10 месяцев»" in version.template
    assert "инвестиционные рекомендации" in version.template
    assert "ТЕХНИЧЕСКАЯ ЧИСТОТА" in version.template
    assert version.template == SYSTEM_PROMPT


def test_existing_active_prompt_is_not_changed_at_runtime(clean_db):
    old = PromptVersion(
        template="old v5 template without source-grounding block",
        status=PromptVersionStatus.ACTIVE,
        notes="v5 — editorial quality: RU terminology and typography, "
        "two-source factual rewrite; seeded 2026-09-08",
    )
    clean_db.add(old)
    clean_db.commit()

    version = get_active_prompt_version(clean_db)
    assert version.id == old.id
    assert version.status == PromptVersionStatus.ACTIVE


def test_seed_preserves_existing_active_prompt_and_is_idempotent(clean_db):
    old = PromptVersion(template="old", status=PromptVersionStatus.ACTIVE, notes="v5")
    clean_db.add(old)
    clean_db.commit()

    first = seed(clean_db)
    second = seed(clean_db)

    assert first.id == second.id
    assert second.status == PromptVersionStatus.ACTIVE
    assert second.notes == "v5"
    assert clean_db.query(PromptVersion).filter_by(notes=PROMPT_V14_NOTES).count() == 0
    clean_db.refresh(old)
    assert old.status == PromptVersionStatus.ACTIVE


def test_seed_bootstraps_v14_only_when_no_prompt_is_active(clean_db):
    version = seed(clean_db)

    assert version.status == PromptVersionStatus.ACTIVE
    assert version.notes == PROMPT_V14_NOTES


def test_custom_admin_prompt_not_auto_upgraded(clean_db):
    custom = PromptVersion(
        template="custom editorial prompt",
        status=PromptVersionStatus.ACTIVE,
        notes="custom — tuned by admin 2026-09-01",
    )
    clean_db.add(custom)
    clean_db.commit()

    version = get_active_prompt_version(clean_db)
    assert version.id == custom.id
    assert version.template == "custom editorial prompt"


def test_v15_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v13 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v13 — proven rules",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v15_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V15_NOTES
    assert candidate.template == f"working v13 rules\n\n{V15_FIDELITY_APPENDIX}"
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v16_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v15 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v15 — proven rules",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v16_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V16_NOTES
    assert candidate.template == f"working v15 rules\n\n{V16_EDITORIAL_STYLE_APPENDIX}"
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v17_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v16 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v16 — proven rules",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v17_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V17_NOTES
    assert candidate.template == f"working v16 rules\n\n{V17_READABILITY_APPENDIX}"
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v18_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v17 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v17 — proven rules",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v18_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V18_NOTES
    assert candidate.template == f"working v17 rules\n\n{V18_RU_EDITORIAL_PRECISION_APPENDIX}"
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v19_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v18 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v18 — proven rules",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v19_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V19_NOTES
    assert candidate.template == f"working v18 rules\n\n{V19_FACTUAL_COVERAGE_APPENDIX}"
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v27_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v26 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v26",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v27_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V27_NOTES
    assert candidate.template == f"working v26 rules\n\n{V27_EDITORIAL_SESSION_APPENDIX}"
    assert "НЕ «ТЕКСТ НА ТЕМУ»" in candidate.template
    assert "перекупленность ≠ перепроданность" in candidate.template
    assert "точка входа" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    # Idempotent
    again = create_v27_from_active(clean_db)
    assert again.id == candidate.id


def test_v28_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v27 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v27",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v28_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V28_NOTES
    assert candidate.template == f"working v27 rules\n\n{V28_TITLE_LEAD_APPENDIX}"
    assert "АНОНС ≠ ЛИД" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE


def test_v29_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v28 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v28",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v29_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V29_NOTES
    assert candidate.template == f"working v28 rules\n\n{V29_AUDIT_FIDELITY_APPENDIX}"
    assert "ЧИСЛО + ОПРЕДЕЛЕНИЕ" in candidate.template
    assert "НЕПОЛНЫЙ ИСТОЧНИК" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    again = create_v29_from_active(clean_db)
    assert again.id == candidate.id


def test_v30_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v28 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v28",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v30_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V30_NOTES
    assert candidate.template == (
        f"working v28 rules\n\n{V30_GLOSSARY_ATTRIBUTION_APPENDIX}"
    )
    assert "custody ≠ AUM" in candidate.template
    assert "безличные" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    again = create_v30_from_active(clean_db)
    assert again.id == candidate.id


def test_v31_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v28 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v28",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v31_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V31_NOTES
    assert candidate.template == (
        f"working v28 rules\n\n{V31_STRUCTURE_SEO_APPENDIX}"
    )
    assert "RU ДЕНЬГИ" in candidate.template
    assert "## Подзаголовок" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    again = create_v31_from_active(clean_db)
    assert again.id == candidate.id


def test_v32_candidate_extends_active_prompt_without_replacing_it(clean_db):
    active = PromptVersion(
        template="working v31 rules",
        status=PromptVersionStatus.ACTIVE,
        notes="v31",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v32_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V32_NOTES
    assert candidate.template == (
        f"working v31 rules\n\n{V32_DOMAIN_TERMS_APPENDIX}"
    )
    assert "POST-QUANTUM / POST-AI" in candidate.template
    assert "ML-KEM ≠ ML-DSA" in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    again = create_v32_from_active(clean_db)
    assert again.id == candidate.id


def test_v42_compact_replaces_stack_without_touching_active(clean_db):
    active = PromptVersion(
        template="huge stacked prompt " * 200,
        status=PromptVersionStatus.ACTIVE,
        notes="v41",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v42_compact_from_active(clean_db)

    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V42_NOTES
    assert candidate.template == COMPACT_SYSTEM_PROMPT
    assert len(candidate.template) < 6000
    assert "Post-quantum / Post-AI" in candidate.template
    assert "до ~10 слов" in candidate.template
    assert "huge stacked prompt" not in candidate.template
    assert clean_db.get(PromptVersion, active.id).status == PromptVersionStatus.ACTIVE
    again = create_v42_compact_from_active(clean_db)
    assert again.id == candidate.id


def test_v43_compact_includes_title_lead_rules(clean_db):
    active = PromptVersion(
        template="old",
        status=PromptVersionStatus.ACTIVE,
        notes="v42",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v43_compact_from_active(clean_db)
    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V43_NOTES
    assert "Без цифр" in candidate.template
    assert "Не копируй заголовок" in candidate.template
    again = create_v43_compact_from_active(clean_db)
    assert again.id == candidate.id


def test_v44_compact_anti_water_sparse(clean_db):
    active = PromptVersion(
        template="old",
        status=PromptVersionStatus.ACTIVE,
        notes="v43",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v44_compact_from_active(clean_db)
    assert candidate.status == PromptVersionStatus.DRAFT
    assert candidate.notes == PROMPT_V44_NOTES
    assert "Факты кончились — СТОП" in candidate.template
    assert "Обобщая" in candidate.template
    assert "hard-min 1500" not in candidate.template
    again = create_v44_compact_from_active(clean_db)
    assert again.id == candidate.id


def test_v45_compact_title_no_figures(clean_db):
    active = PromptVersion(
        template="old",
        status=PromptVersionStatus.ACTIVE,
        notes="v44",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v45_compact_from_active(clean_db)
    assert candidate.notes == PROMPT_V45_NOTES
    assert "без «пять недель»" in candidate.template
    assert "не rippleripple" in candidate.template
    assert create_v45_compact_from_active(clean_db).id == candidate.id


def test_v46_compact_opinion_attribution_and_finance_terms(clean_db):
    active = PromptVersion(
        template="old",
        status=PromptVersionStatus.ACTIVE,
        notes="v45",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v46_compact_from_active(clean_db)
    assert candidate.notes == PROMPT_V46_NOTES
    assert "МНЕНИЕ ≠ ФАКТ" in candidate.template
    assert "Не дописывай SEC" in candidate.template
    assert "Ханке" in candidate.template
    assert "revenue/выручка" in candidate.template
    assert create_v46_compact_from_active(clean_db).id == candidate.id


def test_v47_compact_modality_and_disclosure_caveats(clean_db):
    active = PromptVersion(
        template="old",
        status=PromptVersionStatus.ACTIVE,
        notes="v46",
    )
    clean_db.add(active)
    clean_db.commit()

    candidate = create_v47_compact_from_active(clean_db)
    assert candidate.notes == PROMPT_V47_NOTES
    assert "МОДАЛЬНОСТЬ" in candidate.template
    assert "рекомендовал / призвал" in candidate.template
    assert "ЗАКРЫТОЕ РАСКРЫТИЕ" in candidate.template
    assert "РИСК ≠ ФАКТ" in candidate.template
    assert create_v47_compact_from_active(clean_db).id == candidate.id
