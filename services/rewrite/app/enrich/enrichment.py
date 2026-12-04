from __future__ import annotations

import logging

from common.sponsor_markers import find_sponsor_marker
from common.token_usage import TokenUsage
from rewrite_app.rewrite.openrouter_client import extract_json
from rewrite_app.rewrite.rotation import AllKeysExhaustedError, call_with_rotation
from rewrite_app.rewrite.schemas import EnrichResultSchema
from rewrite_app.settings import RewriteSettings
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Regenerate-on-invalid-JSON budget (ТЗ §4.20) — after this many failed
# attempts the caller dead-letters instead of retrying forever.
MAX_ATTEMPTS = 3

ENRICH_SYSTEM_PROMPT = """\
Ты извлекаешь структурированные факты из новостных материалов об одном
инфоповоде (кластер источников, возможно на разных языках) для UNUM
(theunum.io). НЕ переписывай текст — только извлекай факты из того, что
дано, ничего не додумывай и не округляй цифры.

Верни строго один JSON-объект по схеме:
{
  "facts": [{"kind": "who|what|when|number|quote|essence", "text": "..."}],
  "press_release": <bool>,
  "regulated": <bool>,
  "market_sensitive": <bool>,
  "fact_conflict": <bool>,
  "fact_conflict_note": "<если fact_conflict — в чём именно источники расходятся>",
  "political_core": <bool>,
  "promotional_or_partner": <bool>,
  "exclusion_evidence": "<короткая цитата или точное объяснение, если один из флагов true>"
}
Обязательно:
- Один факт kind=essence: одно предложение — ГЛАВНАЯ суть новости
  (кто / что произошло), без оценок и без новых деталей.
- Все числа/суммы/%/цены/даты из текстов — отдельные kind=number (или when
  для дат), значение ТОЧНО как в источнике (не «около», не пересчёт).
- who / what / quote — имена, роли, действия, дословные цитаты.
- press_release: материал похож на официальный пресс-релиз компании/проекта.
- regulated: касается регулирования или регуляторов (SEC, CFTC, MiCA и т.п.).
- market_sensitive: может повлиять на рыночные/инвестиционные решения.
- fact_conflict: ТОЛЬКО при взаимоисключающих утверждениях об одном и том
  же факте (одна и та же сумма раунда / имя персоны / дата события /
  статус сделки). По умолчанию false. НЕ ставь true из‑за:
  • разных акцентов, формулировок, заголовков или объёма деталей;
  • цен/курсов актива, снятых в разное время (минуты–сутки);
  • одной суммы в $ и её же приблизительного эквивалента в €/£ (курс);
  • «около / roughly / ~» vs точной цифры из другого источника;
  • разных цитат или комментариев экспертов без спора о hard facts.
  Если fact_conflict=true — fact_conflict_note ОБЯЗАТЕЛЕН: что именно
  противоречит чему (цифра A vs цифра B). Без конкретной пары — false.
- political_core: главная суть материала — политика (выборы, партии, политик,
  межгосударственный конфликт или политическая борьба), а не рынок/технология.
  false, если ядро — компания/продукт/рынок/крипто, даже когда фигурируют
  Senate hearing, регулятор, санкции или «national security» как фон к бизнесу
  (пример: CEO Nvidia в сенате про чипы). Упоминание закона само по себе
  не делает материал политическим.
- promotional_or_partner: true ТОЛЬКО если ЭТОТ материал — реклама / advertorial /
  paid post / спонсорская статья (badge Sponsored / Partner Content / Presented by
  относится к самой статье). false, если:
  • в навигации сайта есть раздел «Partner Content» / «Sponsored» (TechCrunch,
    Al Jazeera и т.п.) — это chrome, не метка статьи;
  • в тексте есть «partners», «alongside», «built with» про студии/коллаборации;
  • обычный новостной пресс-релиз или репортаж о продукте (тогда press_release).
- exclusion_evidence: заполни только при political_core или promotional_or_partner;
  укажи краткое основание строго из источника (не выдумывай page label).
Без markdown-разметки, без текста до/после JSON.
"""


def enrich_cluster(
    db: Session,
    settings: RewriteSettings,
    *,
    sources_text: str,
    force_provider: str | None = None,
    force_model: str | None = None,
    reasoning_effort: str | None = None,
) -> tuple[EnrichResultSchema, str, str, TokenUsage]:
    """Returns (result, key_alias_used, model_used, token_usage). Raises RuntimeError
    after MAX_ATTEMPTS failed regenerate attempts — caller writes the
    dead-letter record (ТЗ §4.20)."""
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            content, key_alias, model, token_usage = call_with_rotation(
                db,
                api_keys=settings.llm_provider_keys(db),
                system_prompt=ENRICH_SYSTEM_PROMPT,
                user_prompt=f"Источники кластера:\n\n{sources_text}",
                anthropic_model=settings.anthropic_model,
                openai_model=settings.openai_model,
                qwen_model=settings.qwen_model,
                qwen_base_url=settings.qwen_base_url,
                advance=True,
                force_provider=force_provider,
                force_model=force_model,
                reasoning_effort=reasoning_effort,
            )
            data = extract_json(content)
            result = EnrichResultSchema.model_validate(data)
            # Deterministic override: LLM often misses page «Sponsored» badges
            # that survive only as a compliance prefix in the source text.
            marker = find_sponsor_marker(sources_text)
            if marker and not result.promotional_or_partner:
                result.promotional_or_partner = True
                result.exclusion_evidence = (
                    result.exclusion_evidence or f"sponsored/partner source marker «{marker}»"
                )
                logger.info("enrich forced promotional_or_partner from marker «%s»", marker)
            # Drop hollow conflict flags — models love fact_conflict=true without a note.
            if result.fact_conflict and not (result.fact_conflict_note or "").strip():
                logger.info("enrich cleared fact_conflict without note")
                result.fact_conflict = False
            return result, key_alias, model, token_usage
        except AllKeysExhaustedError:
            raise  # no point regenerating — no key can even be reached
        except (ValueError, KeyError) as exc:
            logger.warning("enrich attempt %d/%d failed: %s", attempt, MAX_ATTEMPTS, exc)
            last_error = exc
    raise RuntimeError(f"EnrichCluster failed after {MAX_ATTEMPTS} attempts: {last_error}")
