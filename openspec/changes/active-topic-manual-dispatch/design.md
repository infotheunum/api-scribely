# Design: active-topic-manual-dispatch

## Context

Документ: `docs/Режим_Curated_Dispatch_Черновик.md`.
Ingest/cluster остаются всегда. Rewrite — только в активном `dispatch.mode`.

## Decisions

1. **Mutex** — `dispatch.mode`: при `manual` `run_dispatch_cycle` no-op для LLM;
   при `auto` theme-rewrite tick и hourly trends no-op.
2. **Тренды** — группировка свежих кластеров/raw по cosine embedding за
   скользящие 6ч; min 3 materials / 2 sources; cron `0 8-17 * * *` Europe/Minsk.
3. **Pick** — `POST theme-rewrite { active_topic_id }` → job; worker собирает
   synthetic cluster из `member_refs` и гоняет существующий Enrich/Rewrite.
4. **Draft** — `generation_mode` + `generation_meta`; auto-путь пишет `auto`.
5. **Switch** — `manual→auto` cancels `queued` theme jobs.

## Risks

- Мало RSS в окне → пустой список тем (ожидаемо).
- Synthetic cluster для theme не должен попадать в auto select_top (нет
  IN_TOPIC undrafted без job, либо topic_status помечаем иначе).

## Defaults

| Key | Value |
|-----|-------|
| `dispatch.mode` | `auto` |
| window hours | 6 |
| min materials / sources | 3 / 2 |
| theme queue TTL | 24h |
