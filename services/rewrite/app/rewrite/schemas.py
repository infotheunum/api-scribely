from __future__ import annotations

import re

from common.rewrite_body_format import normalize_body_paragraphs, paragraph_count
from common.rewrite_body_limits import (
    BODY_MIN_CHARS,
    BODY_NEAR_MISS_CHARS,
    SPARSE_BODY_MIN_CHARS,
)
from common.rewrite_output_locales import DEFAULT_OUTPUT_LOCALES, locale_enabled
from common.ru_copy_cleanup import normalize_ru_copy_cleanup
from common.ru_money_typography import normalize_ru_money_typography
from common.text_spaces import normalize_plain_spaces
from pydantic import BaseModel, Field, ValidationInfo, model_validator

# Structured contracts the LLM's JSON response is validated against (ТЗ
# §4.20 "жёсткая JSON-схема") — anything that doesn't parse into these
# goes to regenerate/dead-letter, never straight to a Draft.


class ExtractedFactSchema(BaseModel):
    kind: str  # who|what|when|number|quote|essence
    text: str


class EnrichResultSchema(BaseModel):
    facts: list[ExtractedFactSchema] = Field(default_factory=list)
    press_release: bool = False
    regulated: bool = False
    market_sensitive: bool = False
    fact_conflict: bool = False
    fact_conflict_note: str = ""
    political_core: bool = False
    promotional_or_partner: bool = False
    exclusion_evidence: str = ""


class SeoPackSchema(BaseModel):
    seo_title: str = ""
    seo_description: str = ""
    slug: str = ""
    og_title: str = ""
    og_description: str = ""
    focus_keyphrase: str = ""
    keywords: list[str] = Field(default_factory=list)


class ImageBriefSchema(BaseModel):
    image_brief: str
    image_mood: str = ""
    image_subjects: list[str] = Field(default_factory=list)
    image_style: str = ""
    image_do_not: list[str] = Field(default_factory=list)
    image_alt: str
    image_caption: str = ""
    image_source_suggestion: str = ""


def _collapse_doubled_slug(slug: str) -> str:
    """Fix model glitches like ``rippleripple`` → ``ripple``."""
    cleaned = re.sub(r"[^a-z0-9-]+", "", (slug or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if len(cleaned) >= 6 and len(cleaned) % 2 == 0:
        half = len(cleaned) // 2
        if cleaned[:half] == cleaned[half:] and "-" not in cleaned[:half]:
            return cleaned[:half]
    return cleaned


class TagCandidateSchema(BaseModel):
    slug: str
    name: str

    @model_validator(mode="after")
    def _normalize_slug(self) -> TagCandidateSchema:
        self.slug = _collapse_doubled_slug(self.slug)
        self.name = (self.name or "").strip()
        if not self.slug and self.name:
            self.slug = _collapse_doubled_slug(
                re.sub(r"[^a-z0-9]+", "-", self.name.casefold()).strip("-")
            )
        return self


_YO_MAP = str.maketrans({"ё": "е", "Ё": "Е"})
_NON_GUILLEMET_QUOTES = re.compile(r'(["“”„‟])([^"“”„‟\n]+)(["“”„‟])')
_UNSUPPORTED_RU_CHARS = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def _no_yo(text: str) -> str:
    return text.translate(_YO_MAP)


def _normalize_ru_quotes(text: str) -> str:
    """Use one editorial quotation style while preserving unpaired punctuation for retry."""
    previous = None
    while previous != text:
        previous = text
        text = _NON_GUILLEMET_QUOTES.sub(r"«\2»", text)
    return text


def _active_locales(info: ValidationInfo) -> tuple[str, ...]:
    ctx = info.context or {}
    raw = ctx.get("locales") if isinstance(ctx, dict) else None
    if isinstance(raw, (list, tuple)) and raw:
        return tuple(str(item) for item in raw)
    return DEFAULT_OUTPUT_LOCALES


def _body_min_chars(info: ValidationInfo) -> int:
    """Read the source-proportional floor passed by the orchestrator safely.

    Absolute floor is SPARSE_BODY_MIN_CHARS (truncated RSS). Normal sources still
    pass BODY_MIN_CHARS via orchestrator profile; we only clamp below sparse.
    """
    ctx = info.context or {}
    raw = ctx.get("body_min_chars") if isinstance(ctx, dict) else None
    try:
        return max(SPARSE_BODY_MIN_CHARS, int(raw))
    except (TypeError, ValueError):
        return BODY_MIN_CHARS


class RewriteResultSchema(BaseModel):
    title_en: str = ""
    body_en: str = ""
    title_ru: str = ""
    body_ru: str = ""
    title_en_variants: list[str] = Field(default_factory=list)
    title_ru_variants: list[str] = Field(default_factory=list)
    sponsor_flag: bool = False
    press_release_flag: bool = False
    disclaimer_flag: bool = False
    suggested_category_slug: str = ""
    tags: list[TagCandidateSchema] = Field(default_factory=list)
    seo_en: SeoPackSchema = Field(default_factory=SeoPackSchema)
    seo_ru: SeoPackSchema = Field(default_factory=SeoPackSchema)
    image_brief: ImageBriefSchema

    @model_validator(mode="after")
    def _normalize_spaces(self) -> RewriteResultSchema:
        # Same class of fix as ё→е: free models emit em/nbsp/narrow spaces.
        self.title_en = normalize_plain_spaces(self.title_en)
        self.title_ru = normalize_plain_spaces(self.title_ru)
        self.body_en = normalize_plain_spaces(self.body_en)
        self.body_ru = normalize_plain_spaces(self.body_ru)
        self.title_en_variants = [normalize_plain_spaces(t) for t in self.title_en_variants]
        self.title_ru_variants = [normalize_plain_spaces(t) for t in self.title_ru_variants]
        self.seo_en.seo_title = normalize_plain_spaces(self.seo_en.seo_title)
        self.seo_en.seo_description = normalize_plain_spaces(self.seo_en.seo_description)
        self.seo_en.og_title = normalize_plain_spaces(self.seo_en.og_title)
        self.seo_en.og_description = normalize_plain_spaces(self.seo_en.og_description)
        self.seo_en.focus_keyphrase = normalize_plain_spaces(self.seo_en.focus_keyphrase)
        self.seo_en.keywords = [normalize_plain_spaces(k) for k in self.seo_en.keywords]
        self.seo_ru.seo_title = normalize_plain_spaces(self.seo_ru.seo_title)
        self.seo_ru.seo_description = normalize_plain_spaces(self.seo_ru.seo_description)
        self.seo_ru.og_title = normalize_plain_spaces(self.seo_ru.og_title)
        self.seo_ru.og_description = normalize_plain_spaces(self.seo_ru.og_description)
        self.seo_ru.focus_keyphrase = normalize_plain_spaces(self.seo_ru.focus_keyphrase)
        self.seo_ru.keywords = [normalize_plain_spaces(k) for k in self.seo_ru.keywords]
        self.image_brief.image_brief = normalize_plain_spaces(self.image_brief.image_brief)
        self.image_brief.image_alt = normalize_plain_spaces(self.image_brief.image_alt)
        self.image_brief.image_caption = normalize_plain_spaces(self.image_brief.image_caption)
        return self

    @model_validator(mode="after")
    def _normalize_and_validate_active_locales(self, info: ValidationInfo) -> RewriteResultSchema:
        locales = _active_locales(info)
        body_min_chars = _body_min_chars(info)
        bodies: list[tuple[str, str]] = []
        if locale_enabled(locales, "en"):
            self.body_en = normalize_body_paragraphs(self.body_en, expected=None)
            bodies.append(("body_en", self.body_en))
            if len(self.title_en.strip()) < 10:
                raise ValueError("title_en must be at least 10 characters")
        else:
            self.title_en = ""
            self.body_en = ""
            self.title_en_variants = []
            self.seo_en = SeoPackSchema()
        if locale_enabled(locales, "ru"):
            self.body_ru = normalize_body_paragraphs(self.body_ru, expected=None)
            bodies.append(("body_ru", self.body_ru))
            if len(self.title_ru.strip()) < 10:
                raise ValueError("title_ru must be at least 10 characters")
        else:
            self.title_ru = ""
            self.body_ru = ""
            self.title_ru_variants = []
            self.seo_ru = SeoPackSchema()

        for field_name, body in bodies:
            count = paragraph_count(body)
            if not 1 <= count <= 6:
                raise ValueError(
                    f"{field_name} must have 1 to 6 paragraphs "
                    f"(got {count})"
                )
            length = len(body)
            # Accept near-miss (e.g. 1431 vs 1500) — full regenerate rarely adds
            # real source mass and often dead-letters after MAX_ATTEMPTS.
            if length + BODY_NEAR_MISS_CHARS < body_min_chars:
                raise ValueError(
                    f"{field_name} must be at least {body_min_chars} chars (got {length})"
                )
        return self

    @model_validator(mode="after")
    def _enforce_no_yo(self, info: ValidationInfo) -> RewriteResultSchema:
        # Style guide (§ "без «ё»") is a hard rule — free-tier models
        # don't reliably honor it via prompting alone (live-observed:
        # "объёмов", "подчёркивает" slipped through), so it's enforced
        # deterministically here rather than left to model compliance.
        locales = _active_locales(info)
        if not locale_enabled(locales, "ru"):
            return self
        self.title_ru = _no_yo(self.title_ru)
        self.body_ru = _no_yo(self.body_ru)
        self.title_ru_variants = [_no_yo(t) for t in self.title_ru_variants]
        self.seo_ru.seo_title = _no_yo(self.seo_ru.seo_title)
        self.seo_ru.seo_description = _no_yo(self.seo_ru.seo_description)
        self.seo_ru.slug = _no_yo(self.seo_ru.slug)
        self.seo_ru.og_title = _no_yo(self.seo_ru.og_title)
        self.seo_ru.og_description = _no_yo(self.seo_ru.og_description)
        self.seo_ru.focus_keyphrase = _no_yo(self.seo_ru.focus_keyphrase)
        self.seo_ru.keywords = [_no_yo(k) for k in self.seo_ru.keywords]
        return self

    @model_validator(mode="after")
    def _enforce_ru_typography_and_charset(self, info: ValidationInfo) -> RewriteResultSchema:
        locales = _active_locales(info)
        if not locale_enabled(locales, "ru"):
            return self
        fields = (
            "title_ru",
            "body_ru",
        )
        def _ru_public(value: str) -> str:
            return normalize_ru_copy_cleanup(
                normalize_ru_money_typography(_normalize_ru_quotes(value))
            )

        for field in fields:
            setattr(self, field, _ru_public(getattr(self, field)))
        self.title_ru_variants = [_ru_public(value) for value in self.title_ru_variants]
        for field in (
            "seo_title",
            "seo_description",
            "og_title",
            "og_description",
            "focus_keyphrase",
        ):
            setattr(self.seo_ru, field, _ru_public(getattr(self.seo_ru, field)))
        self.seo_ru.keywords = [_ru_public(value) for value in self.seo_ru.keywords]

        public_text = " ".join(
            [getattr(self, field) for field in fields]
            + self.title_ru_variants
            + [
                self.seo_ru.seo_title,
                self.seo_ru.seo_description,
                self.seo_ru.og_title,
                self.seo_ru.og_description,
                self.seo_ru.focus_keyphrase,
                *self.seo_ru.keywords,
            ]
        )
        if _UNSUPPORTED_RU_CHARS.search(public_text):
            raise ValueError("Russian public fields must not contain CJK characters")
        if any(char in public_text for char in '"“”„‟'):
            raise ValueError("Russian public fields must use only « » quotation marks")
        return self
