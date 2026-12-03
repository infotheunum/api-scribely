# Proposal: modality / certainty fidelity (editorial NSA/PQC)

## Why

Редакторская оценка (дек 2026): ИИ хорошо сжимает объём, но поднимает
степень достоверности — «рекомендовало»→«обязало», снимает оговорку о
неназванном закрытом раскрытии, превращает «исходить из риска» в
«главную угрозу представляют», склеивает публичные papers Anthropic с
private disclosure.

Автофильтр `hedges` ловил только hedge у цифр и не видел эту класс ошибок.

## What Changes

- Новый детерминированный `modality_check` (в бандле `filters.hedges`):
  modality_upgrade, caveat_drop, assumption_as_fact, private_public_conflation.
- COMPACT prompt v47 DRAFT: лестница модальности, закрытое раскрытие, риск≠факт.
- Seed на старте rewrite создаёт v47 DRAFT (активация — Admin).

## Capabilities

- `rewrite-modality-certainty`: MUST flag soft→hard upgrades and dropped
  unnamed-disclosure caveats.

## Impact

- `services/rewrite/app/rewrite/modality_check.py`, `hedge_check.py`
- `prompt/style_guide.py` COMPACT, `versions.py` v47, `seed.py`
- Editor card: findings under existing `hedges` filter
