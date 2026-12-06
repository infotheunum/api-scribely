from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from common.rewrite_body_limits import (
    BODY_TARGET_MAX,
    BODY_TARGET_MIN,
    SPARSE_SOURCE_CHARS,
    SPARSE_TARGET_MAX,
    SPARSE_TARGET_MIN,
    body_min_chars_for_source,
    is_sparse_source,
)
from common.rewrite_output_locales import (
    fill_inactive_locale_fields,
    get_output_locales,
    locale_enabled,
)
from common.seo_review import review_draft_seo
from common.site_categories import site_category_prompt_block
from common.theme_result_preview import preview_from_rewrite_payload
from common.token_usage import TokenUsage
from db.app_settings import get_setting
from db.models import PromptVersion
from pydantic import ValidationError
from rewrite_app.prompt.style_guide import (
    BODY_LENGTH_RULE,
    BODY_SOFT_MAX_CHARS,
    REWRITE_FIDELITY_CONTRACT,
)
from rewrite_app.rewrite.financial_glossary import get_glossary, glossary_prompt_block
from rewrite_app.rewrite.openrouter_client import extract_json
from rewrite_app.rewrite.rewrite_review import run_rewrite_review
from rewrite_app.rewrite.rotation import AllKeysExhaustedError, call_with_rotation
from rewrite_app.rewrite.schemas import RewriteResultSchema
from rewrite_app.settings import RewriteSettings
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

class RewriteRejectedError(RuntimeError):
    """One-shot rewrite produced text that failed validation / quality gate.

    ``preview`` is the raw or validated title/body so editors can read what the
    model wrote even when the draft is not accepted. Usage fields travel with
    the preview so theme accept-from-preview can fill Draft token columns.
    """

    def __init__(
        self,
        message: str,
        *,
        preview: dict | None = None,
        token_usage: TokenUsage | None = None,
        model: str | None = None,
        key_alias: str | None = None,
    ):
        super().__init__(message)
        from common.theme_result_preview import attach_llm_usage_to_preview

        usage = token_usage or TokenUsage()
        self.preview = attach_llm_usage_to_preview(
            preview or {},
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            model=model,
            key_alias=key_alias,
        )
        self.token_usage = usage
        self.model = model
        self.key_alias = key_alias


# One LLM rewrite pass only. Short body / validation / quality fail → surface to
# the theme Queue for manual regenerate or skip (no auto length/fact editor).
MAX_ATTEMPTS = 1
QUALITY_REQUIRED_FACT_LIMIT = 12
QUALITY_REQUIRED_NUMBER_LIMIT = 3

# AppSetting: block rewrite acceptance when filters 1–5 report critical findings
# even if full quality_gate (semantic LLM) is off. Default ON after Dec 2026 audit.
CRITICAL_FACTS_BLOCK_KEY = "quality_gate.critical_facts_block"
CRITICAL_FACTS_BLOCK_DEFAULT = True

# Markers live in common.source_quality — keep import for tests that patch here.


def _quality_required_facts(facts_text: str) -> str:
    """Choose a reviewable critical-fact set without hiding the full registry.

    Enrichment intentionally extracts every number and date. Requiring a critic
    (or deterministic missing-check) to keep every figure from a multi-article
    cluster made nearly every rewrite dead-letter. Cap total facts and how many
    ``number`` rows enter the must-keep set.
    """
    lines = [line for line in facts_text.splitlines() if line.lstrip().startswith("- [")]
    if len(lines) <= QUALITY_REQUIRED_FACT_LIMIT:
        # Still cap numbers even on short registries.
        selected: list[str] = []
        numbers = 0
        for line in lines:
            if line.lstrip().startswith("- [number]"):
                if numbers >= QUALITY_REQUIRED_NUMBER_LIMIT:
                    continue
                numbers += 1
            selected.append(line)
        return "\n".join(selected) if selected else facts_text

    selected = []
    numbers = 0
    # Cover the event, principal actor, timing and first material figure first.
    for kind in ("essence", "who", "when", "number", "what"):
        marker = f"- [{kind}]"
        match = next((line for line in lines if line.lstrip().startswith(marker)), None)
        if match and match not in selected:
            if kind == "number":
                numbers += 1
            selected.append(match)

    for line in lines:
        if len(selected) >= QUALITY_REQUIRED_FACT_LIMIT:
            break
        if line in selected:
            continue
        if line.lstrip().startswith("- [number]"):
            if numbers >= QUALITY_REQUIRED_NUMBER_LIMIT:
                continue
            numbers += 1
        selected.append(line)
    return "\n".join(selected[:QUALITY_REQUIRED_FACT_LIMIT])


@dataclass(frozen=True)
class BodyLengthProfile:
    """Prompt-only target derived from the supplied source, not its summary."""

    source_chars: int
    target_min: int
    target_max: int
    hard_min: int


def source_looks_incomplete(sources_text: str) -> bool:
    """RSS excerpt / paywall stubs must not be treated as full articles."""
    from common.source_quality import source_text_looks_incomplete

    return source_text_looks_incomplete(sources_text)


def _body_length_profile(
    sources_text: str,
    *,
    incomplete: bool | None = None,
    source_body_chars: int | None = None,
) -> BodyLengthProfile:
    """Aim the editorial band from source volume.

    Truncated/sparse sources use a reduced hard-min and target so the model is
    not forced to invent water to clear 1500–2500 (Dec 2026 audit). Richer
    sources keep the standard aspiration band.

    Prefer ``source_body_chars`` (sum of excerpts only) when provided — theme
    cards wrap titles/URLs into sources_text and falsely cleared the 1000-char
    sparse gate, demanding body_ru≥1500 from short DE/EN wires.
    """
    wrapped_chars = len(sources_text.strip())
    source_chars = (
        max(0, int(source_body_chars))
        if source_body_chars is not None
        else wrapped_chars
    )
    sparse = is_sparse_source(source_chars) or bool(incomplete)
    if sparse:
        # Keep real mass for the floor (incomplete long text → up to 500);
        # never force hard-min above available characters.
        sparse_mass = min(source_chars, SPARSE_SOURCE_CHARS - 1) if source_chars else 0
        hard_min = body_min_chars_for_source(sparse_mass)
        return BodyLengthProfile(
            source_chars, SPARSE_TARGET_MIN, SPARSE_TARGET_MAX, hard_min
        )
    hard_min = body_min_chars_for_source(source_chars)
    if source_chars <= 5000:
        return BodyLengthProfile(
            source_chars, BODY_TARGET_MIN, BODY_TARGET_MAX, hard_min
        )
    return BodyLengthProfile(
        source_chars, BODY_TARGET_MIN, BODY_SOFT_MAX_CHARS, hard_min
    )


def _output_schema_hint(locales: list[str], profile: BodyLengthProfile) -> str:
    """JSON shape for the model — only active locales need full text."""
    lines = [
        "Верни строго один JSON-объект (без markdown, без текста до/после) по этой схеме:",
        "{",
    ]
    if locale_enabled(locales, "en"):
        lines.append(
            f'  "title_en": "...", "body_en": "... (цель {profile.target_min}-'
            f'{profile.target_max}, '
            f'min {profile.hard_min}, абзацы по фактам через \\n\\n без потолка)",'
        )
        lines.append('  "title_en_variants": ["...", "..."],')
        lines.append(
            '  "seo_en": {"seo_title": "...", "seo_description": "...", "slug": "...", '
            '"og_title": "...", "og_description": "...", "focus_keyphrase": "...", '
            '"keywords": ["...", "..."]},'
        )
    else:
        lines.append(
            '  "title_en": "", "body_en": "", "title_en_variants": [], '
            '"seo_en": {"seo_title": "", "seo_description": "", "slug": "", '
            '"og_title": "", "og_description": "", "focus_keyphrase": "", "keywords": []},'
        )
    if locale_enabled(locales, "ru"):
        lines.append(
            f'  "title_ru": "...", "body_ru": "... (цель {profile.target_min}-'
            f'{profile.target_max}, '
            f'min {profile.hard_min}, абзацы по фактам через \\n\\n без потолка)",'
        )
        lines.append('  "title_ru_variants": ["...", "..."],')
        lines.append(
            '  "seo_ru": {"seo_title": "...", "seo_description": "...", "slug": "...", '
            '"og_title": "...", "og_description": "...", "focus_keyphrase": "...", '
            '"keywords": ["...", "..."]},'
        )
    else:
        lines.append(
            '  "title_ru": "", "body_ru": "", "title_ru_variants": [], '
            '"seo_ru": {"seo_title": "", "seo_description": "", "slug": "", '
            '"og_title": "", "og_description": "", "focus_keyphrase": "", "keywords": []},'
        )
    lines.extend(
        [
            '  "sponsor_flag": <bool>, "press_release_flag": <bool>, "disclaimer_flag": <bool>,',
            '  "suggested_category_slug": "... (slug из списка категорий CMS)",',
            '  "tags": [{"slug": "...", "name": "..."}],',
            '  "image_brief": {',
            '    "image_brief": "...", "image_mood": "...", "image_subjects": ["..."],',
            '    "image_style": "...", "image_do_not": ["..."],',
            '    "image_alt": "...", "image_caption": "...", "image_source_suggestion": "..."',
            "  }",
            "}",
            f"Генерируй полноценный текст ТОЛЬКО для локалей: {', '.join(locales)}. "
            "Для остальных языков оставь пустые строки как в схеме выше.",
        ]
    )
    return "\n".join(lines)


def _body_length_rule(locales: list[str], profile: BodyLengthProfile) -> str:
    parts: list[str] = []
    if locale_enabled(locales, "en"):
        parts.append(
            f"- body_en: цель {profile.target_min}–{profile.target_max}, "
            f"hard-min {profile.hard_min} (свыше {BODY_SOFT_MAX_CHARS} ок), "
            "абзацы по смысловым блокам через \\n\\n — без лимита «не больше N»"
        )
    if locale_enabled(locales, "ru"):
        parts.append(
            f"- body_ru: цель {profile.target_min}–{profile.target_max}, "
            f"hard-min {profile.hard_min} (свыше {BODY_SOFT_MAX_CHARS} ок), "
            "абзацы по смысловым блокам через \\n\\n — без лимита «не больше N»"
        )
    if not parts:
        return BODY_LENGTH_RULE
    return (
        "ОБЪЁМ ТЕЛА (цель зависит от объема исходников; ниже hard-min = regenerate; "
        "верхняя редакционная граница — 4 000 символов):\n"
        + "\n".join(parts)
        + f"\n- Активные языки: {', '.join(locales)}. "
        "Не генерируй текст на выключенных языках."
        f"\n- В исходниках передано около {profile.source_chars} символов. "
        f"Стремись к {profile.target_min}–{profile.target_max}; "
        f"минимум {profile.hard_min}."
    )


def _build_user_prompt(
    *,
    sources_text: str,
    facts_text: str,
    flags_text: str,
    style_overlay_note: str,
    locales: list[str],
    profile: BodyLengthProfile,
) -> str:
    return (
        f"Источники кластера:\n{sources_text}\n\n"
        f"Извлечённые факты:\n{facts_text}\n\n"
        f"Флаги контекста:\n{flags_text}\n\n"
        f"{style_overlay_note}\n\n"
        f"{_output_schema_hint(locales, profile)}"
    )


def _reviewable_rewrite_text(result: RewriteResultSchema) -> str:
    """Send every public text field to the editor, not just the article body."""
    return json.dumps(
        {
            "title_en": result.title_en,
            "body_en": result.body_en,
            "title_en_variants": result.title_en_variants,
            "seo_en": result.seo_en.model_dump(),
            "title_ru": result.title_ru,
            "body_ru": result.body_ru,
            "title_ru_variants": result.title_ru_variants,
            "seo_ru": result.seo_ru.model_dump(),
            "tags": [tag.model_dump() for tag in result.tags],
        },
        ensure_ascii=False,
    )


def _plain_rewrite_text(result: RewriteResultSchema) -> str:
    """Plain titles+bodies for deterministic filters 1–5."""
    parts = [result.title_en, result.body_en, result.title_ru, result.body_ru]
    return "\n\n".join(part for part in parts if part and part.strip())


def rewrite_cluster(
    db: Session,
    settings: RewriteSettings,
    prompt_version: PromptVersion,
    *,
    sources_text: str,
    facts_text: str,
    flags_text: str,
    style_overlay_note: str = "Оверлей стиля не назначен — используй house style.",
    prefer_key_alias: str | None = None,
    force_provider: str | None = None,
    force_model: str | None = None,
    reasoning_effort: str | None = None,
    source_body_chars: int | None = None,
) -> tuple[RewriteResultSchema, str, str, TokenUsage, dict]:
    """Returns (result, key_alias_used, model_used, token_usage). Raises RuntimeError
    after MAX_ATTEMPTS failed regenerate attempts (ТЗ §4.20 dead-letter)."""
    locales = get_output_locales(db)
    quality_required_facts = _quality_required_facts(facts_text)
    incomplete_source = source_looks_incomplete(sources_text)
    if source_body_chars is not None and is_sparse_source(source_body_chars):
        incomplete_source = True
    profile = _body_length_profile(
        sources_text,
        incomplete=incomplete_source,
        source_body_chars=source_body_chars,
    )
    effective_flags = flags_text
    if incomplete_source:
        effective_flags = (
            f"{flags_text}\n"
            "- source_incomplete=true: оригинал похож на RSS-фрагмент/excerpt; "
            "не достраивай отсутствующие разделы, пиши только из переданного текста."
        ).strip()
    user_prompt = _build_user_prompt(
        sources_text=sources_text,
        facts_text=facts_text,
        flags_text=effective_flags,
        style_overlay_note=style_overlay_note,
        locales=locales,
        profile=profile,
    )

    system_prompt = (
        f"{prompt_version.template.rstrip()}\n\n{_body_length_rule(locales, profile)}\n\n"
        f"{REWRITE_FIDELITY_CONTRACT}\n\n"
        f"{glossary_prompt_block(get_glossary(db))}\n\n"
        f"{site_category_prompt_block(db)}"
    )
    critical_facts_block = bool(
        get_setting(db, CRITICAL_FACTS_BLOCK_KEY, CRITICAL_FACTS_BLOCK_DEFAULT)
    )
    last_error: Exception | None = None
    attempts_used = 0
    provider_keys = settings.llm_provider_keys(db)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts_used = attempt
        data: dict = {}
        try:
            content, key_alias, model, token_usage = call_with_rotation(
                db,
                api_keys=provider_keys,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                anthropic_model=settings.anthropic_model,
                openai_model=settings.openai_model,
                qwen_model=settings.qwen_model,
                qwen_base_url=settings.qwen_base_url,
                prefer_key_alias=prefer_key_alias,
                advance=False,
                force_provider=force_provider,
                force_model=force_model,
                reasoning_effort=reasoning_effort,
            )
            data = fill_inactive_locale_fields(extract_json(content), locales)
            result = RewriteResultSchema.model_validate(
                data,
                context={"locales": locales, "body_min_chars": profile.hard_min},
            )
            hint = f"{result.title_en} {result.body_en} {result.title_ru} {result.body_ru}"
            from common.site_categories import resolve_site_category_slug

            result.suggested_category_slug = resolve_site_category_slug(
                result.suggested_category_slug,
                db=db,
                hint_text=hint,
            )
            seo_review_report = review_draft_seo(
                title_en=result.title_en,
                body_en=result.body_en,
                seo_title_en=result.seo_en.seo_title,
                seo_description_en=result.seo_en.seo_description,
                focus_keyphrase_en=result.seo_en.focus_keyphrase,
                og_title_en=result.seo_en.og_title,
                og_description_en=result.seo_en.og_description,
                slug_en=result.seo_en.slug,
                title_ru=result.title_ru,
                body_ru=result.body_ru,
                seo_title_ru=result.seo_ru.seo_title,
                seo_description_ru=result.seo_ru.seo_description,
                focus_keyphrase_ru=result.seo_ru.focus_keyphrase,
                og_title_ru=result.seo_ru.og_title,
                og_description_ru=result.seo_ru.og_description,
                slug_ru=result.seo_ru.slug,
            )
            gate_strict = bool(get_setting(db, "quality_gate.enabled", False))
            # Always run deterministic filters 1–5 so editors see QA flags even
            # when the hard gate is off. Paid semantic LLM (6) only in strict mode.
            # Dec 2026 audit: critical findings from filters 1–5 block by default
            # via quality_gate.critical_facts_block (independent of semantic LLM).
            approved, issues, review_report, _, _, quality_usage = run_rewrite_review(
                db,
                settings,
                sources_text=sources_text,
                facts_text=facts_text,
                required_facts_text=quality_required_facts,
                rewritten_text=_reviewable_rewrite_text(result),
                rewrite_plain_text=_plain_rewrite_text(result),
                translate_sources=bool(
                    get_setting(db, "review.translate_originals.enabled", False)
                )
                and gate_strict,
                run_semantic=gate_strict,
                title_body_pairs=[
                    ("en", result.title_en, result.body_en),
                    ("ru", result.title_ru, result.body_ru),
                ],
            )
            review_report["all_extracted_facts"] = facts_text
            review_report["quality_gate_required_facts"] = quality_required_facts
            review_report["source_incomplete"] = incomplete_source
            if gate_strict:
                review_report["quality_gate_mode"] = "strict"
            elif critical_facts_block:
                review_report["quality_gate_mode"] = "critical_facts_block"
            else:
                review_report["quality_gate_mode"] = "advisory"
            if quality_usage is not None:
                token_usage += quality_usage
            if not approved and (gate_strict or critical_facts_block):
                raise RewriteRejectedError(
                    "quality gate failed: " + "; ".join(issues[:8]),
                    preview=preview_from_rewrite_payload(result.model_dump()),
                    token_usage=token_usage,
                    model=model,
                    key_alias=key_alias,
                )
            # Surface advisory failures as draft flags for Unum / Scribely queue.
            banned_findings = (
                ((review_report.get("filters") or {}).get("banned") or {}).get("findings")
                or []
            )
            if any(f.get("category") == "investment" for f in banned_findings):
                result.disclaimer_flag = True
            review_report["seo_review_report"] = seo_review_report
            return result, key_alias, model, token_usage, review_report
        except AllKeysExhaustedError:
            raise
        except RewriteRejectedError:
            raise
        except ValidationError as exc:
            logger.warning(
                "rewrite one-shot validation failed: %s",
                exc,
            )
            raise RewriteRejectedError(
                f"RewriteCluster failed after {attempts_used} attempts: {exc}",
                preview=preview_from_rewrite_payload(data),
                token_usage=token_usage,
                model=model,
                key_alias=key_alias,
            ) from exc
        except (ValueError, KeyError) as exc:
            logger.warning("rewrite one-shot failed: %s", exc)
            last_error = exc
            break
    raise RuntimeError(
        f"RewriteCluster failed after {attempts_used} attempts: {last_error}"
    )
