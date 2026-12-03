# Актуальная тема — отдельный модуль в Scribely — технический черновик

**Статус:** согласовано к реализации (OpenSpec `active-topic-manual-dispatch`)  
**Дата:** 2026-12-03  
**Продуктовое имя в Unum Admin:** **«Актуальная тема»**  
**UI Scribely:** не делаем. Список тем, выбор и свитчи — Unum через M2M API.

> **news-analytics не трогаем** — только пример UX «тренд + счётчик».  
> Scribely смотрит **только свои RSS** (реестр `Source` → `RawItem` / `NewsCluster`).  
> Никаких чужих API, AA-материалов и внешних лент для «Актуальной темы».

---

## 1. Что хотим (коротко)

1. Код авто-генерации **оставляем**, но worker в каждый момент работает **в одном режиме** — без двойной LLM-нагрузки.
2. Переключатель по API: `dispatch.mode = auto | manual`.
3. Модуль «Актуальная тема» (только при `manual`):
   - каждый рабочий час — тренды из **своих RSS**;
   - Unum забирает список (тема + число материалов/источников);
   - редактор выбирает → Scribely пишет статью по корпусу темы.
4. Черновики — в ту же очередь `Draft` / Export, с полем:

| `generation_mode` | Откуда |
|-------------------|--------|
| `auto` | Старый dispatch |
| `manual` | Ручной выбор актуальной темы |

---

## 2. Схема (только Scribely + Unum)

```mermaid
flowchart TB
  IN[Ingest + cluster<br/>всегда, дешёвый контур] --> MODE{dispatch.mode}
  MODE -->|auto| AUTO[AUTO dispatch → Enrich+Rewrite]
  MODE -->|manual| TREND[hourly active-topics]
  TREND --> API1[GET active-topics]
  API1 --> PICK[POST theme-rewrite]
  PICK --> MAN[MANUAL → Enrich+Rewrite]
  AUTO --> DR[(draft + generation_mode)]
  MAN --> DR
```

**Mutex:** в `auto` tick manual-rewrite **не** гоняет LLM; в `manual` tick auto-dispatch **не** гоняет LLM.  
Ingest/cluster можно оставить всегда (нужны и для трендов, и для возврата в auto) — они не дублируют rewrite.

---

## 3. Почасовые тренды (по аналогии с AA, но своё)

### 3.1. Расписание

```text
Europe/Minsk, рабочие часы (например 08:00–20:00):
  в начале каждого часа → build_active_topics()
  → снимок трендов за скользящее окно
  → у каждого: title, material_count, source_count, cluster_ids / raw_item ids
```

Не «один раз утром за 6 часов на весь день».  
В **08:00** — окно ~последние N часов на этот момент; в **09:00** — снова свежий прогон, и т.д.

| Параметр | Рекомендация MVP |
|----------|------------------|
| Cron | `0 8-17 * * *` Europe/Minsk (только при `dispatch.mode=manual`) |
| Окно | скользящие **6 часов** *на момент прогона* (как идея окна в AA, но **пересчёт каждый час**) |
| Вход | только свои RSS: свежие `RawItem` / `NewsCluster` + embedding (активные `Source` в реестре) |
| Выход | строки снимка `active_topic_snapshot` + API для Unum |
| Карточка | заголовок тренда, **сколько материалов**, **сколько источников**, score, id для pick |

Ручной «обновить сейчас»: `POST /pipeline/active-topics/rebuild`.

### 3.2. Как кластеризовать тренды (внутри Scribely)

Не копируем код AA. Переиспользуем то, что уже есть:

- эмбеддинги на `RawItem` / centroid на `NewsCluster` (dedup);
- за окно берём undrafted / свежие кластеры (и/или raw), группируем близкие по cosine (порог как в dedup или чуть мягче для «темы»);
- отсекаем мелкие группы (`min_materials`, `min_sources` — AppSetting);
- rank ≈ объём + разнообразие источников + свежесть;
- в карточку: лучший title, counts, список `cluster_id` / `raw_item_id` для последующей генерации.

Точные пороги — в реализации; смысл: **редактор видит «о чём шумит лента» и сколько там статей**.

### 3.3. Таблица снимка (эскиз)

```text
active_topic_snapshot
─────────────────────
id              UUID
built_at        timestamptz   -- начало часа / время прогона
window_hours    int
title           text
score           float
material_count  int
source_count    int
member_refs     jsonb         -- [{cluster_id|raw_item_id, title, url, source_name}]
status          active | superseded
created_at      timestamptz
```

Каждый hourly-прогон помечает предыдущий час `superseded` (или храним историю, а GET отдаёт последний `built_at`).

---

## 4. Принципы

| Принцип | Решение |
|--------|---------|
| Один режим = одна LLM-нагрузка | `dispatch.mode` mutex: либо auto-rewrite, либо manual-rewrite |
| Код AUTO сохраняем | Логику `select_top_clusters` не переписываем; в `manual` просто не вызываем |
| news-analytics | не используем / не правим |
| Источники трендов | только свои RSS |
| Тренды | hourly-модуль; имеет смысл в `manual` (в `auto` можно не строить или строить без rewrite) |
| Manual | отдельный модуль + `theme_rewrite_job` |
| Draft | `generation_mode = auto \| manual` |
| API only | Unum; `/ui` не делаем |

---

## 5. Worker и переключение mode (без двойной нагрузки)

```mermaid
flowchart TB
  M{dispatch.mode}
  M -->|auto| A[run_dispatch_cycle<br/>Enrich+Rewrite]
  M -->|auto| A2[theme_rewrite tick: SKIP]
  M -->|manual| B[run_dispatch_cycle: SKIP]
  M -->|manual| B2[active-topics hourly + theme_rewrite queue]
```

| Mode | Ingest / cluster | AUTO dispatch (LLM) | Active-topics hourly | Theme-rewrite (LLM) |
|------|------------------|---------------------|----------------------|---------------------|
| `auto` | да | **да** | нет (или idle) | **нет** |
| `manual` | да | **нет** | **да** | **да** (только queued pick) |

`PUT /pipeline/dispatch-mode`:

- `auto → manual`: auto-dispatch стоп со следующего тика; включаются тренды + ручная очередь; висящие auto in-flight дожимаются.
- `manual → auto`: theme-rewrite LLM стоп; `queued` jobs → `cancelled`; auto-dispatch снова; тренды можно не считать.
- Недопустимо: оба rewrite-контура активны сразу.

AppSetting: `dispatch.mode` = `auto` | `manual` (default `auto`).

---

## 6. Данные manual-генерации

### 6.1. `theme_rewrite_job`

Как раньше: очередь заданий после pick редактора.

Вариант входа MVP (проще): Unum шлёт `active_topic_id` (снимок) → Scribely сам подтягивает `member_refs` и тела из БД.  
Не нужно таскать огромный payload материалов с Unum.

```http
POST /pipeline/theme-rewrite
{ "active_topic_id": "uuid", "angle": "…", "queued_by": "…" }
```

Альтернатива: Unum может передать явный `materials[]` — запасной путь, не обязателен в MVP.

### 6.2. Draft

```text
generation_mode   auto | manual   DEFAULT auto
generation_meta   jsonb  -- active_topic_id, angle, material_count, …
```

Export отдаёт эти поля; опционально `?generation_mode=manual`.

---

## 7. M2M API (Unum)

Prefix: `/integrations/theunum/v1`  
Auth: Bearer `THEUNUM_INTEGRATION_TOKEN`.

### 7.1. Переключение режима (mutex, обязательно)

```http
GET|PUT /pipeline/dispatch-mode
```

```json
{
  "mode": "manual",
  "allowed_modes": ["auto", "manual"],
  "updated_at": "2026-12-03T09:00:00Z",
  "side_effects": { "cancelled_theme_queued": 2 }
}
```

Worker читает `dispatch.mode` на каждом tick: **только один** rewrite-контур.  
`POST theme-rewrite` при `mode=auto` → **409** `mode_is_auto`.

### 7.2. Актуальные темы (для экрана; осмысленно в `manual`)

```http
GET /pipeline/active-topics
POST /pipeline/active-topics/rebuild
```

Ответ:

```json
{
  "built_at": "2026-12-03T09:00:00+03:00",
  "window_hours": 6,
  "items": [
    {
      "id": "uuid",
      "title": "…",
      "material_count": 7,
      "source_count": 4,
      "score": 12.3,
      "headlines": ["…", "…"]
    }
  ]
}
```

### 7.3. Генерация по выбранной теме

```http
GET  /pipeline/manual-models
POST /pipeline/theme-rewrite
GET  /pipeline/theme-rewrite?status=…
DELETE /pipeline/theme-rewrite
```

`POST` body (manual only): `{ active_topic_id, angle?, llm_model?, reasoning_effort? }`.  
Allowlist: только OpenAI GPT (`gpt-4.1-mini` default, `gpt-5-mini` / `gpt-5` / `gpt-5.2`); для GPT-5\* — `reasoning_effort`: `minimal|low|medium|high` (default `low`).

→ job → Draft с `generation_mode=manual` (только если `dispatch.mode=manual`).

---

## 8. Качество статьи

Тот же контур, что у auto: COMPACT-промпт, `rewrite_body_limits`, fact_diff, SEO, sponsor-check, без воды на тонком корпусе.  
Для manual в brief: опереться на **весь корпус темы**, не один пресс-релиз.

---

## 9. Сценарий

```mermaid
sequenceDiagram
  participant W as Scribely worker
  participant UA as Unum Admin
  participant Ed as Редактор

  UA->>W: PUT dispatch-mode manual
  Note over W: auto-rewrite SKIP; только manual
  Note over W: 09:00 — build_active_topics
  W->>W: окно 6ч → тренды + counts
  Ed->>UA: Актуальная тема
  UA->>W: GET active-topics
  W-->>UA: темы + material_count / source_count
  Ed->>UA: Выбрал → Сгенерировать
  UA->>W: POST theme-rewrite
  W->>W: Enrich+Rewrite → Draft manual
  UA->>W: GET drafts
  Note over UA,W: Откат: PUT mode=auto → manual LLM off, auto снова
```

---

## 10. Откат

- `PUT dispatch-mode` → `auto`: worker снова только на авто-rewrite; queued theme jobs cancel.
- Код auto-отбора не вырезаем.
- Двойной LLM-контур не допускается ни в одном состоянии.

---

## 11. Вне MVP

- LLM-копирайт whyNow/angles на карточке тренда.
- UI в Scribely `/ui`.

---

## 12. Критерии приёмки

1. `mode=auto`: auto-rewrite работает как сейчас; theme-rewrite / hourly trends **не** жгут LLM.
2. `mode=manual`: auto-dispatch **не** создаёт Draft; работают тренды + pick → `generation_mode=manual`.
3. Нет состояния, где оба rewrite-контура активны сразу.
4. Тренды только из своих RSS; Export отдаёт `generation_mode`.
5. news-analytics не участвует.

---

## 13. Порядок внедрения

1. Согласовать черновик (mutex mode + свои RSS + manual модуль).
2. OpenSpec: `dispatch.mode` + active-topics + theme-rewrite + Draft.generation_mode.
3. Unum Admin: свитч mode + экран тем.
4. Пилот.

---

## 14. Открытые вопросы

1. Окно тренда: 6ч / 3ч / 12ч?
2. Cron 08–20 только будни?
3. `min_materials` / `min_sources` (старт: 3 / 2)?

**Дефолты:** окно 6ч; cron 08–17 Europe/Minsk; min 3 / 2; default mode `auto`.
