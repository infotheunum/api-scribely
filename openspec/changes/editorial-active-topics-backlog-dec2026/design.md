# Design: editorial-active-topics-backlog-dec2026

## Current state (observed)

| # | Requirement | Status |
|---|-------------|--------|
| 1 | Hide after Generate | **PARTIAL** — `claim_active_topic` → PICKED + same-story siblings; **нет** return/retry после `failed` |
| 2 | RU titles | **NOT DONE** — `_best_title` берёт язык источника |
| 3 | Drop gpt-4o-mini | **NOT DONE** — default в `manual_llm_catalog.py` |
| 4 | Manual refresh | **DONE** — `POST …/active-topics/rebuild` + Admin button + live |
| 5 | Nav order | **NOT DONE** — AdminSidebar: Тема → Черновики → Статьи |
| 6 | Speed | **NOT DONE** — `THEME_BATCH_SIZE=1`, sequential fulltext→enrich→rewrite |
| 7 | H2 / structure | **PARTIAL** — prompt `##` + `rewrite_body_format`; lists/tables слабо |
| 8 | Quality testing | **docs** — не код |

## Decisions

### D1 — Failed job recovery
- **Retry:** `POST /pipeline/theme-rewrite` с тем же `active_topic_id` после
  перевода снимка обратно в `ACTIVE` (или отдельный `POST …/retry`
  создающий новый job и оставляющий topic claimed).
- Предпочтительный UX: кнопки на failed job в очереди —
  «Повторить» (новый job, topic остаётся PICKED) и «Вернуть в список»
  (topic → ACTIVE, job остаётся failed/cancelled для аудита).
- Same-story fingerprint **не** блокирует retry того же topic id;
  блокирует только параллельный pick соседней карточки.

### D2 — RU title at build
- После выбора `_best_title` (canonical sense) — если язык ≠ `ru`,
  вызвать дешёвый translate (тот же OpenAI mini/4.1-mini **только для
  title**, не полный рерайт) → поле `title` snapshot = RU.
- Сохранять `title_original` в JSON member/headlines или отдельной
  колонке не требуется в v1: достаточно `headlines[]` как были.
- Rebuild/hourly одинаковый путь — один helper `ensure_ru_topic_title`.
- Кэш: не переводить повторно одинаковый EN-title в окне retention
  (hash → AppSetting/memory optional; v1 можно без кэша).

### D3 — Model catalog
- Удалить `gpt-4o-mini` из `MANUAL_LLM_MODELS`.
- `DEFAULT_MANUAL_MODEL_ID = "gpt-4.1-mini"`.
- Resolve: если клиент пришлёт legacy `gpt-4o-mini` → map на default
  (не 422), чтобы не ломать старые Admin вкладки до деплоя.

### D4 — Manual refresh
- Код есть; в волне 1 только UX polish при дырах (spinner/error text).
- Не менять семантику exclude PICKED / story fingerprint.

### D5 — Admin nav
- В `AdminSidebar` news group: Статьи → Черновики AI → Актуальная тема.
- Только порядок; пути/permissions без изменений.

### D6 — Latency
- Wave 1 (safe):
  - cap источников на theme materialize (например top-N by tier/body_chars,
    setting `dispatch.theme_max_sources`, default 4–5);
  - parallel `fetch_full_text` для member URLs (`asyncio`/`ThreadPool`);
  - telemetry: durations fulltext/enrich/rewrite в job meta или logs.
- Wave 2 (после замеров): ужать enrich facts / skip duplicate bodies.
- Не резать fact_conflict/quality ниже текущего advisory baseline.

### D7 — Structure
- Prompt: H2 (`##`) SHALL для body выше порога длины; короткие
  материалы — без искусственных H2.
- Lists — advisory в style_guide; tables — out of wave 1.

## Risks / rollback

- RU translate adds latency/cost на hourly rebuild (~40 titles) —
  batch or skip if already Cyrillic-heavy.
- Source cap may drop minority language quotes — prefer tier-1 keep.
- Default model change: Admin must refresh catalog cache.

## Cross-repo

Admin tasks живут в `admin.theunum.io` (отдельный PR); в `tasks.md`
помечены `[admin]`.
