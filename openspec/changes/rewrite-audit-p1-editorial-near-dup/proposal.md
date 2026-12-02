# Proposal: rewrite audit P1b — editorial near-dup before dispatch

## Why

Аудит C10 / дек 2026: dedup склеивает один RSS-сюжет, но разные углы одного
события уходят отдельными кластерами и оба получают рерайт. Нужен gate до
Enrich/Rewrite.

## What Changes

- `QuarantineReason.EDITORIAL_NEAR_DUPLICATE`
- Helper `find_editorial_near_duplicate` — cosine vs embeddings недавно
  задрафченных кластеров
- AppSetting-пороги (defaults в коде):
  `dispatch.editorial_near_dup_enabled` (true),
  `dispatch.editorial_near_dup_threshold` (0.92),
  `dispatch.editorial_near_dup_hours` (48)
- Вызов в `run_dispatch_cycle` до EnrichCluster

## Non-goals

- LLM ConfirmDuplicate на этом шаге
- Сравнение с undrafted peers в очереди
- Glossary/hedges (P1a)

## Impact

Worker dispatch; меньше дублей в Export queue; рост quarantine.
