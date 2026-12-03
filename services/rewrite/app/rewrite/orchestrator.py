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

# Short body_ru (<1500) is the main dead-letter path; give one extra regenerate
# before deferring the cluster for six hours and starving the fresh queue.
MAX_ATTEMPTS = 3
QUALITY_REQUIRED_FACT_LIMIT = 12
QUALITY_REQUIRED_NUMBER_LIMIT = 3

# AppSetting: block rewrite acceptance when filters 1–5 report critical findings
# even if full quality_gate (semantic LLM) is off. Default ON after Dec 2026 audit.
CRITICAL_FACTS_BLOCK_KEY = "quality_gate.critical_facts_block"
CRITICAL_FACTS_BLOCK_DEFAULT = True

_INCOMPLETE_SOURCE_MARKERS = (
    "read the full story",
    "read more",
    "continue reading",
    "subscribe to continue",
    "subscribers only",
    "paywall",
    "читать далее",
    "читайте полностью",
    "полный текст",
    "для продолжения",
    "оформите подписку",
)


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
    text = (sources_text or "").strip()
    if is_sparse_source(len(text)):
        return True
    lowered = text.lower()
    return any(marker in lowered for marker in _INCOMPLETE_SOURCE_MARKERS)


def _body_length_profile(
    sources_text: str, *, incomplete: bool | None = None
) -> BodyLengthProfile:
    """Aim the editorial band from source volume.

    Truncated/sparse sources use a reduced hard-min and target so the model is
    not forced to invent water to clear 1500–2500 (Dec 2026 audit). Richer
    sources keep the standard aspiration band.
    """
    source_chars = len(sources_text.strip())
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


def _is_body_length_error(exc: ValidationError) -> bool:
    """Whether the previous structured answer can be safely length-edited."""
    return any(
        "must be at least" in (message := str(error.get("msg", "")))
        and ("body_en" in message or "body_ru" in message)
        for error in exc.errors()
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
            f'min {profile.hard_min}, 1–6 абзацев по фактам)",'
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
            f'min {profile.hard_min}, 1–6 абзацев по фактам)",'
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
            "1–6 абзацев по количеству смысловых блоков через \\n\\n"
        )
    if locale_enabled(locales, "ru"):
        parts.append(
            f"- body_ru: цель {profile.target_min}–{profile.target_max}, "
            f"hard-min {profile.hard_min} (свыше {BODY_SOFT_MAX_CHARS} ок), "
            "1–6 абзацев по количеству смысловых блоков через \\n\\n"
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
) -> tuple[RewriteResultSchema, str, str, TokenUsage, dict]:
    """Returns (result, key_alias_used, model_used, token_usage). Raises RuntimeError
    after MAX_ATTEMPTS failed regenerate attempts (ТЗ §4.20 dead-letter)."""
    locales = get_output_locales(db)
    quality_required_facts = _quality_required_facts(facts_text)
    incomplete_source = source_looks_incomplete(sources_text)
    profile = _body_length_profile(sources_text, incomplete=incomplete_source)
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
    retry_note = ""
    previous_draft_json = ""
    provider_keys = settings.llm_provider_keys(db)
    length_editor_active = False
    active_bodies = " и ".join(
        name
        for name, code in (("body_en", "en"), ("body_ru", "ru"))
        if locale_enabled(locales, code)
    )
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            editor_preferred_alias = (
                "anthropic"
                if length_editor_active and provider_keys.get("anthropic")
                else prefer_key_alias
            )
            content, key_alias, model, token_usage = call_with_rotation(
                db,
                api_keys=provider_keys,
                system_prompt=system_prompt,
                user_prompt=user_prompt + retry_note,
                anthropic_model=settings.anthropic_model,
                openai_model=settings.openai_model,
                qwen_model=settings.qwen_model,
                qwen_base_url=settings.qwen_base_url,
                prefer_key_alias=editor_preferred_alias,
                advance=False,
                force_provider=force_provider,
                force_model=force_model,
                reasoning_effort=reasoning_effort,
            )
            data = fill_inactive_locale_fields(extract_json(content), locales)
            previous_draft_json = json.dumps(data, ensure_ascii=False)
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
            if not approved and (gate_strict or critical_facts_block):
                raise ValueError("quality gate failed: " + "; ".join(issues[:8]))
            if quality_usage is not None:
                token_usage += quality_usage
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
        except ValidationError as exc:
            logger.warning(
                "rewrite attempt %d/%d validation failed: %s",
                attempt,
                MAX_ATTEMPTS,
                exc,
            )
            last_error = exc
            if _is_body_length_error(exc) and previous_draft_json:
                length_editor_active = True
                retry_note = (
                    "\n\nРЕДАКТОРСКИЙ ПРОХОД ПО ДЛИНЕ. Ниже предыдущий JSON-черновик, "
                    "который нельзя заменять новым сюжетом. Верни полный JSON в той же схеме. "
                    f"Расширь {active_bodies} до {profile.target_min}–"
                    f"{profile.target_max} символов "
                    f"(но не менее {profile.hard_min}), "
                    "сохранив все подтвержденные факты, даты, цифры, имена и три абзаца. "
                    "Дополняй только сведениями из исходных материалов; не добавляй новых фактов "
                    "и не меняй смысл.\n\n"
                    f"ПРЕДЫДУЩИЙ_JSON:\n{previous_draft_json}"
                )
            else:
                length_editor_active = False
                retry_note = (
                    f"\n\nПРЕДЫДУЩИЙ ОТВЕТ ОТКЛОНЁН: {str(exc)[:400]}. "
                    f"{active_bodies}: hard-min {profile.hard_min} "
                    f"(цель {profile.target_min}–{profile.target_max}; "
                    f"свыше {BODY_SOFT_MAX_CHARS} допустимо), ровно 3 абзаца "
                    f"через \\n\\n. Активные языки: {', '.join(locales)}. "
                    f"Если коротко — РАСШИРЬ тот же смысл только материалом "
                    f"из источников (контекст, атрибуция, пояснения). "
                    f"НЕ выдумывай цифры/%/суммы/даты и НЕ меняй сюжет."
                )
        except (ValueError, KeyError) as exc:
            logger.warning(
                "rewrite attempt %d/%d failed: %s",
                attempt,
                MAX_ATTEMPTS,
                exc,
            )
            last_error = exc
            if previous_draft_json:
                length_editor_active = True
                retry_note = (
                    f"\n\nРЕДАКТОРСКИЙ ПРОХОД ПО ФАКТАМ. Замечания проверки: {str(exc)[:1200]}. "
                    "Ниже предыдущий JSON-черновик. Верни полный JSON в той же схеме, "
                    "исправь только перечисленные нарушения по исходным материалам и сохрани "
                    "остальной подтвержденный смысл. Не добавляй неподтвержденных фактов, "
                    "цифр, дат, имён или источников.\n\n"
                    f"ПРЕДЫДУЩИЙ_JSON:\n{previous_draft_json}"
                )
            else:
                retry_note = (
                    f"\n\nПРЕДЫДУЩИЙ ОТВЕТ ОТКЛОНЁН ПРОВЕРКОЙ: {str(exc)[:1200]}. "
                    "Исправь только перечисленные нарушения, сверяясь с оригиналами. "
                    "Не добавляй новых фактов, цифр, дат, имён или источников."
                )
    raise RuntimeError(f"RewriteCluster failed after {MAX_ATTEMPTS} attempts: {last_error}")
