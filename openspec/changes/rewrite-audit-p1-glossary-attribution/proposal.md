# Proposal: rewrite audit P1 — glossary, hedges, attribution

## Why

Редакционный аудит дек 2026 (F03/F04, F05, F07/F08, C07/C08): рерайтер
путает смысл метрик (OI↔оборот, AUM↔custody), снимает hedges с цифр и
подставляет безличных «экспертов». P0 закрыл hard-block critical filters и
sparse volume; нужна детерминированная сверка терминов и атрибуции.

## What Changes

- AppSetting `rewrite.financial_glossary` — пары «маркер источника →
  запрещённая подмена в рерайте» + seed-миграция.
- Filter `glossary` в `run_filters_1_5`.
- Filter `hedges`: если у цифры в источнике есть hedge, а в рерайте цифра
  без hedge — finding.
- `quote_check`: безличные эксперты/участники рынка вне кавычек, которых
  нет в источнике → critical.
- Инжект glossary-блока в system prompt оркестратора.
- Prompt v30 DRAFT appendix (краткий glossary + hedges/attribution reminder).

## Non-goals

- Полноценный LLM glossary pipeline.
- Смысловые дубли до dispatch (отдельный P1b change).
- Автоактивация v30 на prod (только DRAFT через `create_v30_from_active`).

## Impact

- `services/rewrite` filters + orchestrator prompt.
- Alembic seed AppSetting.
- Отчёт `review_report.filters` получает ключи `glossary`, `hedges`.
