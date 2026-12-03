# Proposal: Редакционный бэклог «Актуальные темы» (дек 2026)

## Why

Редакция UNUM сформулировала пакет требований к manual dispatch
(Google Doc, дек 2026): скрытие тем после старта генерации с возвратом
при ошибке, русские заголовки карточек, упрощение каталога моделей,
ручной rebuild (уже есть — дожать UX), порядок меню Admin, ускорение
рерайта, осмысленные H2/структура, продолжение аудита качества.

Часть пунктов уже закрыта кодом (claim → PICKED, same-story dedupe,
POST `/active-topics/rebuild`). Нужно закрыть пробелы и зафиксировать
остальное как staged delivery, не смешивая process-only п.8 с кодом.

## What Changes

1. **Retry / return after failed theme job** — при `failed`/`cancelled`
   темы: API «вернуть в список» (ACTIVE) и/или «повторить генерацию»
   без ручного обхода claim.
2. **RU titles on active topics** — при `build_active_topic_snapshots`
   (hourly + manual rebuild) заголовок карточки всегда на русском
   (перевод с сохранением имён/тикеров), исходный EN при необходимости
   в meta/headlines.
3. **Drop GPT-4o mini from manual catalog** — убрать из
   `manual_llm_catalog`; default → `gpt-4.1-mini` (после короткого
   сравнения cost/latency с редакцией — зафиксировать в design).
4. **Manual refresh** — подтвердить/дожать UX статуса rebuild
   (уже есть endpoint); без регресса exclude PICKED / no-dupe.
5. **Admin nav order** (репо `admin.theunum.io`) — Статьи → Черновики AI
   → Актуальная тема.
6. **Generation latency spike + quick wins** — метрики стадий
   (fulltext / enrich / rewrite); лимит источников на theme job;
   опционально параллельный fulltext; без потери фактологии.
7. **Structure** — усилить обязательные H2 для развёрнутых материалов;
   списки по необходимости; таблицы — later (non-goal волны 1).
8. **Quality testing** — Non-goal кода: продолжать по
   `docs/Аудит_Качества_Рерайта_Дек2026.md`.

## Non-goals

- Авто+manual параллельный rewrite.
- Полный Markdown/таблицы в Export в волне 1.
- UI `/ui` Scribely как SoT (пульт — Unum Admin).
- Автоматический «идеальный» quality score вместо редакционного аудита.

## Impact

- **api-scribely:** `active_topics`, theme-rewrite M2M, `manual_llm_catalog`,
  theme_pipeline latency/source caps, prompt/style_guide (H2).
- **admin.theunum.io:** sidebar order; Active Topics retry UX; model select.
- Export contract: без ломающих полей; опционально `title_source` /
  `title_ru` в active-topics payload — согласовать с Admin.
