# Tasks: editorial-active-topics-backlog-dec2026

## Wave A — UX gaps (быстрые wins)

- [x] **A1.** M2M: return topic to ACTIVE after failed/cancelled job + Admin
      кнопки «Вернуть в список» / «Повторить» на failed jobs
      (`active_topics` + `theme_pipeline` + `[admin]` ActiveTopicsPage)
      — api-scribely #328, api.theunum.io #2048, admin #1581
- [x] **A2.** `[admin]` Порядок меню News: Статьи → Черновики AI →
      Актуальная тема (`AdminSidebar.tsx`) — admin #1580
- [x] **A3.** Убрать `gpt-4o-mini` из `manual_llm_catalog`; default
      `gpt-4.1-mini`; legacy map; тесты catalog; `[admin]` убедиться что
      селект подхватывает новый default — api-scribely #327
- [x] **A4.** Проверить manual rebuild UX (статус/ошибка); только polish
      если дыры — ok as-is (spinner + live toast), polish не нужен

## Wave B — RU titles

- [x] **B1.** Helper `ensure_ru_topic_title` + detect already-RU
      (`libs/common/topic_title_ru.py`)
- [x] **B2.** Встроить в `build_active_topic_snapshots` (hourly + rebuild);
      `_best_title` предпочитает уже-RU headline среди источников
- [x] **B3.** Тесты (mock translate); без ключа — fallback на оригинал

## Wave B′ — Trends cadence

- [x] **B4.** Hourly active-topics rebuild once per hour in **auto** (and
      manual); theme-rewrite LLM stays manual-only

## Wave C — Latency + structure

- [ ] **C1.** Setting `dispatch.theme_max_sources` + selection by tier/body
- [ ] **C2.** Parallel fulltext fetch in theme materialize
- [ ] **C3.** Stage timing logs / meta on theme jobs
- [ ] **C4.** Prompt/style_guide: H2 for long-form only; тест на format
- [ ] **C5.** Замер до/после на 3–5 реальных theme jobs (зафиксировать
      в PR / audit note)

## Wave D — Process (no code gate)

- [ ] **D1.** Продолжить редакционный аудит по
      `docs/Аудит_Качества_Рерайта_Дек2026.md` (п.8 ТЗ) — вне этого PR

## Order of PRs

1. A2 admin-only (можно параллельно)
2. A3 catalog (api-scribely → admin)
3. A1 retry/return (api + admin)
4. B1–B3 RU titles
5. C1–C5 latency/structure
