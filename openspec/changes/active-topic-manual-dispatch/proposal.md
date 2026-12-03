# Proposal: Актуальная тема — manual dispatch mutex

## Why

Авто-dispatch жжёт LLM на десятки/сотни черновиков в день, из которых
редакция публикует существенно меньше. Нужен режим, где редактор в Unum
выбирает тему из трендов **своих RSS** Scribely и генерирует только выбранное.
Старый auto остаётся и переключается одним API-флагом без двойной нагрузки.

## What Changes

- AppSetting `dispatch.mode` = `auto` | `manual` (default `auto`) — mutex
  rewrite-контуров на worker
- Hourly снимок трендов `ActiveTopicSnapshot` из своих RawItem/NewsCluster
  (окно 6ч, счётчики materials/sources)
- Очередь `ThemeRewriteJob` + tick → Enrich/Rewrite → Draft
  `generation_mode=manual`
- M2M: `dispatch-mode`, `active-topics`, `theme-rewrite`
- Export: `generation_mode` (+ meta), фильтр `?generation_mode=`

## Non-goals

- Изменения news-analytics
- UI Scribely `/ui`
- LLM whyNow/angles на карточках трендов
- Параллельный auto+manual rewrite

## Impact

Worker scheduler/dispatch; api M2M + Export; новые таблицы; Unum Admin
потребляет контракт отдельно.
