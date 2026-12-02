## Context

P0 (`rewrite-audit-p0-fidelity`) включает `critical_facts_block` на filters
1–5. Новые детерминированные findings должны попадать в тот же контур.

## Decisions

1. **Glossary как confusion pairs, не полный словарь**
   JSON: `{source_markers: [...], confused_as: [...], label: "..."}`.
   Срабатывает, когда источник содержит marker, а рерайт — confused_as
   (и не содержит ни один source_marker). Severity: critical.

2. **Hedges рядом с числами**
   Окно ±80 символов вокруг number-like токена. Если source hedge+number,
   rewrite number без hedge → critical. Без попытки семантического
   «прогноз→факт» вне числа.

3. **Impersonal attribution в quote_check**
   Regex по rewrite вне кавычек; если паттерна нет в source → critical.
   Не трогаем `has_attribution` (URL-only) в worker compliance.

4. **FILTER_KEYS расширяем** `glossary`, `hedges` — для editor card и
   `critical_issue_messages`.

## Risks

- False positive glossary на общие слова («оборот» в бытовом смысле).
  Смягчение: срабатывание только при наличии source_marker.
- Hedge «может» слишком широкий — используем фразы/стемы из аудита,
  не одиночное «может» без контекста числа.
