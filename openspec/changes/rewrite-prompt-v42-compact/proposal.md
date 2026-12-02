# Proposal: rewrite prompt v42 compact

## Why

ACTIVE prompt ~35k (stacked appendices) — модель игнорирует правила,
льёт воду. Смена 4o-mini→4.1-mini почти не помогла.

## What Changes

- `COMPACT_SYSTEM_PROMPT` (~4k) + `create_v42_compact_from_active` (DRAFT,
  **замена** шаблона, не append).
- Target body band 2500–3000 → **1800–2300** (меньше давления на filler).
- Banned anti-filler defaults.

## Non-goals

- Full fact-card two-step orchestrator (следующий change).
- Автоактивация на prod.
