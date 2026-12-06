# Proposal: source-quality-gates

## Why

В рерайт часто попадали RSS-тизеры и paywall-lede. Theme уже режет thin
(`≥1000`), но ingest fulltext был только для TIER_1, а auto отдавал все
member без ранжирования. Нужен единый контур: полный оригинал → топ-3 →
rewrite; incomplete/withheld не пишем.

## What Changes

- Ingest: fetch HTML для short/summary на **всех** tier + флаги `Source.config`.
- Shared rank: в Enrich/Rewrite топ-3 member (`is_full_text`, длина, tier).
- Incomplete / withheld → quarantine (auto) или theme fail reason — не sparse-rewrite.
- Doc: `docs/Качество_Источников_и_Поток_Генерации.md`.

## Non-goals

- Density-score, multi-URL mashup enrichment, RU-prefer (отдельные итерации).
- Backfill старых RawItem.
- UI для Source.config (JSON через Admin как сейчас).

## Capabilities

- `source-quality`: ingest fetch, member rank, incomplete quarantine
