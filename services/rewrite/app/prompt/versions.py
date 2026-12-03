from __future__ import annotations

from db.enums import PromptVersionStatus
from db.models import PromptVersion
from rewrite_app.prompt.style_guide import (
    COMPACT_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    V15_FIDELITY_APPENDIX,
    V16_EDITORIAL_STYLE_APPENDIX,
    V17_READABILITY_APPENDIX,
    V18_RU_EDITORIAL_PRECISION_APPENDIX,
    V19_FACTUAL_COVERAGE_APPENDIX,
    V20_FACT_PROPORTIONAL_VOLUME_APPENDIX,
    V27_EDITORIAL_SESSION_APPENDIX,
    V28_TITLE_LEAD_APPENDIX,
    V29_AUDIT_FIDELITY_APPENDIX,
    V30_GLOSSARY_ATTRIBUTION_APPENDIX,
    V31_STRUCTURE_SEO_APPENDIX,
    V32_DOMAIN_TERMS_APPENDIX,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

PROMPT_V14_NOTES = (
    "v14 — atomic number/date bindings, no invented facts or investment advice, "
    "political exclusion and RU terminology safeguards; seeded 2026-09-15"
)
PROMPT_V15_NOTES = (
    "v15 — preserves the active editorial prompt and adds a no-invented-year, "
    "quote-attribution and name-verification appendix; seeded 2026-09-16"
)
PROMPT_V16_NOTES = (
    "v16 — preserves the active editorial prompt and adds natural Russian style, "
    "terminology and SEO-quality safeguards; seeded 2026-09-17"
)

PROMPT_V17_NOTES = (
    "v17 — preserves the active editorial prompt and adds readable news style, "
    "active voice and source-grounded context safeguards; seeded 2026-09-17"
)
PROMPT_V18_NOTES = (
    "v18 — preserves the active editorial prompt and adds Russian word-order, "
    "punctuation and final fidelity safeguards; seeded 2026-09-18"
)
PROMPT_V19_NOTES = (
    "v19 — preserves the active editorial prompt and enforces source-block "
    "coverage over generic rewrite prose; seeded 2026-09-18"
)
PROMPT_V20_NOTES = (
    "v20 — fact-proportional length and flexible paragraph structure; seeded 2026-09-18"
)
PROMPT_V27_NOTES = (
    "v27 — editorial session brief: ≥80% fact coverage, no invented years/names, "
    "invest/direction/anglicism/evaluation guards; seeded 2026-10-05"
)
PROMPT_V28_NOTES = (
    "v28 — announcement title ≠ lead sentence (digit/context in first sentence); "
    "seeded 2026-10-05"
)
PROMPT_V29_NOTES = (
    "v29 — Dec 2026 audit fidelity: date/year lock, number+definition, hedges, "
    "no false causality, no anonymous experts, sparse-source honesty; "
    "seeded 2026-12-02"
)
PROMPT_V30_NOTES = (
    "v30 — financial glossary confusions, hedge retention, impersonal "
    "attribution ban (audit P1); seeded 2026-12-02"
)
PROMPT_V31_NOTES = (
    "v31 — structure/lead digit, RU money typography, SEO OG/slug (audit P2); "
    "seeded 2026-12-02"
)
PROMPT_V32_NOTES = (
    "v41 — domain terms on top of v40: PQ/PAI inversion ban, hash-sigs, "
    "ML-KEM≠ML-DSA, proposed≠approved, roadmap coverage (audit P3); "
    "seeded 2026-12-02"
)
PROMPT_V42_NOTES = (
    "v42 — COMPACT rewrite contract (~4k): replace stacked 35k prompt; "
    "facts-first, anti-filler, PQ/PAI + volume 1800–2300; seeded 2026-12-02"
)
PROMPT_V43_NOTES = (
    "v43 — COMPACT + title≠lead (V28): short announcement title without "
    "digits; lead adds figure/context; seeded 2026-12-02"
)
PROMPT_V44_NOTES = (
    "v44 — COMPACT anti-water on sparse/teaser + volume from user message; "
    "no filler triples; seeded 2026-12-02"
)
PROMPT_V45_NOTES = (
    "v45 — COMPACT: title without figures/word-numbers; tag slug no doubling; "
    "seeded 2026-12-02"
)
PROMPT_V46_NOTES = (
    "v46 — COMPACT: opinion≠fact attribution; no invented SEC/context; "
    "revenue≠доходы, commitments≠долг; Hanke→Ханке; seeded 2026-12-02"
)
PROMPT_V47_NOTES = (
    "v47 — COMPACT: modality ladder (recommend≠mandate); keep unnamed/"
    "private-disclosure caveats; risk≠categorical threat; seeded 2026-12-03"
)


def _create_active(db: Session, *, notes: str) -> PromptVersion:
    version = PromptVersion(
        template=SYSTEM_PROMPT,
        status=PromptVersionStatus.ACTIVE,
        notes=notes,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def get_active_prompt_version(db: Session) -> PromptVersion:
    """Returns the active PromptVersion.

    Fresh DB: bootstrap v14 from style_guide. Existing environments are
    upgraded explicitly by scripts/seed_prompt_version.py; reading a prompt
    must never mutate editorial configuration at runtime.
    """
    active = db.scalar(
        select(PromptVersion).where(PromptVersion.status == PromptVersionStatus.ACTIVE)
    )
    if active is None:
        return _create_active(db, notes=PROMPT_V14_NOTES)

    return active


def create_v15_from_active(db: Session) -> PromptVersion:
    """Create a reviewable v15 candidate by extending, never replacing, v14."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V15_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V15_FIDELITY_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V15_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v16_from_active(db: Session) -> PromptVersion:
    """Create a reviewable v16 candidate without replacing the active template."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V16_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V16_EDITORIAL_STYLE_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V16_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v17_from_active(db: Session) -> PromptVersion:
    """Create a reviewable v17 candidate without replacing the active template."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V17_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V17_READABILITY_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V17_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v18_from_active(db: Session) -> PromptVersion:
    """Create a reviewable v18 candidate without replacing the active template."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V18_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V18_RU_EDITORIAL_PRECISION_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V18_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v19_from_active(db: Session) -> PromptVersion:
    """Create a reviewable v19 candidate without replacing the active template."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V19_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V19_FACTUAL_COVERAGE_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V19_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v20_from_active(db: Session) -> PromptVersion:
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V20_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V20_FACT_PROPORTIONAL_VOLUME_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V20_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v27_from_active(db: Session) -> PromptVersion:
    """Append editorial-session brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V27_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V27_EDITORIAL_SESSION_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V27_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v28_from_active(db: Session) -> PromptVersion:
    """Append title≠lead brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V28_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V28_TITLE_LEAD_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V28_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v29_from_active(db: Session) -> PromptVersion:
    """Append Dec-2026 audit fidelity brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V29_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V29_AUDIT_FIDELITY_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V29_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v30_from_active(db: Session) -> PromptVersion:
    """Append glossary/hedges/attribution brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V30_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V30_GLOSSARY_ATTRIBUTION_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V30_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v31_from_active(db: Session) -> PromptVersion:
    """Append structure/SEO brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V31_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V31_STRUCTURE_SEO_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V31_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v32_from_active(db: Session) -> PromptVersion:
    """Append domain-terms brief as DRAFT without replacing ACTIVE."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V32_NOTES))
    if existing is not None:
        return existing
    active = get_active_prompt_version(db)
    version = PromptVersion(
        template=f"{active.template.rstrip()}\n\n{V32_DOMAIN_TERMS_APPENDIX}",
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V32_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v42_compact_from_active(db: Session) -> PromptVersion:
    """Seed a short rewrite contract as DRAFT (does NOT append to ACTIVE).

    Replaces the piled 35k prompt with COMPACT_SYSTEM_PROMPT so the model
    can actually follow the rules. ACTIVE stays unchanged until activate.
    """
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V42_NOTES))
    if existing is not None:
        return existing
    # Touch ACTIVE so operators still confirm there is a live prompt.
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V42_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v43_compact_from_active(db: Session) -> PromptVersion:
    """Reseed compact contract (includes title≠lead) as DRAFT."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V43_NOTES))
    if existing is not None:
        return existing
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V43_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v44_compact_from_active(db: Session) -> PromptVersion:
    """Reseed compact: sparse anti-water + dynamic volume note."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V44_NOTES))
    if existing is not None:
        return existing
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V44_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v45_compact_from_active(db: Session) -> PromptVersion:
    """Reseed compact: no figures in title + clean tag slugs."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V45_NOTES))
    if existing is not None:
        return existing
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V45_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v46_compact_from_active(db: Session) -> PromptVersion:
    """Reseed compact: opinion attribution + finance glossary cues (audit Hanke)."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V46_NOTES))
    if existing is not None:
        return existing
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V46_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version


def create_v47_compact_from_active(db: Session) -> PromptVersion:
    """Reseed compact: modality / disclosure caveats / risk≠threat (editorial)."""
    existing = db.scalar(select(PromptVersion).where(PromptVersion.notes == PROMPT_V47_NOTES))
    if existing is not None:
        return existing
    get_active_prompt_version(db)
    version = PromptVersion(
        template=COMPACT_SYSTEM_PROMPT,
        status=PromptVersionStatus.DRAFT,
        notes=PROMPT_V47_NOTES,
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    return version
