# Интеграция api-scribely → api.theunum.io (Export API)

Cron на VPS **забирает** AI-черновики из scribely (Railway) для QA и дальнейшей работы на theunum.io.
Scribely **не пушит** данные на VPS — только отдаёт по HTTP по запросу.

**Prefix API:** `/integrations/theunum/v1`  
**Реализация:** `services/api/app/routers/integration_theunum.py`  
**Код cron на VPS:** отдельный репозиторий `api.theunum.io` (здесь только контракт scribely).

---

## Модель безопасности (два слоя)

Запрос из **продукта theunum** к scribely Export API защищён **двумя независимыми проверками на scribely**:

| Слой | Где настраивается | Что проверяет |
|---|---|---|
| **1. Origin (CORS)** | scribely `api` → `CORS_ALLOWED_ORIGINS` | Запрос пришёл **с разрешённого URL** продукта (`https://admin.theunum.io`, `https://theunum.io`, …). Чужой сайт в браузере получит блок CORS **до** API. |
| **2. Service token** | **Оба** бэкенда — **один и тот же секрет** | scribely: `THEUNUM_INTEGRATION_TOKEN` · theunum: `SCRIBELY_INTEGRATION_TOKEN`. Без правильного header → **401**. |

**Оба слоя обязательны**, если theunum **из браузера** (admin / site) ходит в scribely **напрямую**:
- Origin должен быть в `CORS_ALLOWED_ORIGINS`
- В каждом запросе header `X-Theunum-Service-Token: <секрет>` (или `Authorization: Bearer <секрет>`)

**Только token** (без CORS) — когда зовёт **сервер** theunum (NestJS cron / route на VPS): браузер не участвует, CORS не применяется, но **тот же секрет в header обязателен**.

Токен **не** в URL, **не** в frontend-коде публично, **не** JWT rewriter scribely, **не** `INTERNAL_SERVICE_TOKEN`.

### Что прописать на scribely (Railway, сервис `api`)

```env
THEUNUM_INTEGRATION_TOKEN=<один-секрет>
CORS_ALLOWED_ORIGINS=https://admin.theunum.io,https://theunum.io
```

После смены — **redeploy `api`**.

### Что прописать на theunum (VPS, `api.theunum.io`)

```env
SCRIBELY_BASE_URL=https://api-scribely-production.up.railway.app
SCRIBELY_INTEGRATION_TOKEN=<тот-же-секрет>
```

### Заголовок на каждый запрос (theunum → scribely)

```http
X-Theunum-Service-Token: <SCRIBELY_INTEGRATION_TOKEN>
Content-Type: application/json
```

### Если что-то не так

| Симптом | Причина |
|---|---|
| CORS error в браузере | Origin theunum **не** в `CORS_ALLOWED_ORIGINS` scribely |
| **401** | Нет header или секрет **не совпадает** между бэкендами |
| **503** | На scribely не задан `THEUNUM_INTEGRATION_TOKEN` |
| Preflight OPTIONS падает | Origin не в allowlist или header не в `allow_headers` (у нас: `X-Theunum-Service-Token`, `Authorization`, `Content-Type`) |

---

## Шпаргалка: вызов из другого проекта (prod)

Скопируй этот блок в `api.theunum.io` / заметки — не нужно каждый раз объяснять scribely заново.

### Prod URL (scribely)

```
https://api-scribely-production.up.railway.app
```

Все integration-запросы:

```
https://api-scribely-production.up.railway.app/integrations/theunum/v1/drafts
https://api-scribely-production.up.railway.app/integrations/theunum/v1/drafts/{uuid}
https://api-scribely-production.up.railway.app/integrations/theunum/v1/drafts/mark-consumed
https://api-scribely-production.up.railway.app/integrations/theunum/v1/status
```

### Секрет (один на обе стороны)

| Где | Env | Значение |
|---|---|---|
| Railway scribely **`api`** | `THEUNUM_INTEGRATION_TOKEN` | `<секрет>` |
| VPS **`api.theunum.io`** | `SCRIBELY_INTEGRATION_TOKEN` | **тот же** `<секрет>` |

Генерация: `python -c "import secrets; print(secrets.token_urlsafe(48))"`

### Auth — два равнозначных заголовка (не JWT!)

**Вариант A (рекомендуется для server-side / NestJS cron):**

```http
X-Theunum-Service-Token: <SCRIBELY_INTEGRATION_TOKEN>
```

**Вариант B:**

```http
Authorization: Bearer <SCRIBELY_INTEGRATION_TOKEN>
```

Токен **только в header**, **не** в query/URL.  
**Не** `INTERNAL_SERVICE_TOKEN`, **не** JWT rewriter/admin.

| Ответ | Причина |
|---|---|
| **503** | На scribely `api` не задан `THEUNUM_INTEGRATION_TOKEN` |
| **401** | Header отсутствует или секрет не совпадает |

### Сценарий 1: сервер theunum (cron / NestJS route) → scribely

CORS не участвует (не браузер). **Token обязателен.**

```typescript
const headers = {
  "X-Theunum-Service-Token": process.env.SCRIBELY_INTEGRATION_TOKEN!,
  "Content-Type": "application/json",
};

await fetch(`${process.env.SCRIBELY_BASE_URL}/integrations/theunum/v1/drafts?limit=50`, {
  headers,
});
```

### Сценарий 2: браузер theunum → scribely напрямую

**Origin из allowlist + token в header — оба обязательны.**

На scribely уже должно быть:

```env
CORS_ALLOWED_ORIGINS=https://admin.theunum.io,https://theunum.io
THEUNUM_INTEGRATION_TOKEN=<секрет>
```

Запрос **только** со страницы, чей origin в списке (например открыт `https://admin.theunum.io`):

```javascript
fetch("https://api-scribely-production.up.railway.app/integrations/theunum/v1/drafts?limit=50", {
  method: "GET",
  headers: {
    "X-Theunum-Service-Token": "<секрет — лучше прокси через api.theunum.io, не светить в FE>",
    "Content-Type": "application/json",
  },
});
```

Если origin не в allowlist — браузер заблокирует ответ (CORS), даже с правильным token.

**Безопаснее:** браузер → `api.theunum.io` (свой JWT/session) → сервер theunum добавляет `X-Theunum-Service-Token` → scribely. Тогда CORS scribely не нужен для FE, token остаётся только на VPS.

### Минимальный flow cron (без cursor, если ≤50 drafts)

```
1. GET  /integrations/theunum/v1/drafts?limit=50
       Header: X-Theunum-Service-Token: <token>
2. if items.length === 0 && meta.reason_code !== 'queue_empty' && meta.reason_code !== 'generation_outside_hours' → alert
3. save each item to VPS DB (dedupe по draft.id)
4. POST /integrations/theunum/v1/drafts/mark-consumed
       Body: { "items": [{ "draft_id": "...", "theunum_reference_id": "..." }] }
       Header: X-Theunum-Service-Token: <token>
```

`cursor` — **не обязателен** на первом запросе; нужен только если `has_more: true`.

---

## Направление данных

```mermaid
flowchart LR
  subgraph railway [Railway scribely]
    Worker[worker]
    Rewrite[rewrite gRPC]
    Api[api FastAPI]
    PgS[(Postgres)]
    Worker --> Rewrite
    Worker --> PgS
    Api --> PgS
  end

  subgraph vps [VPS theunum.io]
    Cron[cron NestJS]
    ApiT[api.theunum.io]
    PgT[(Postgres)]
    Cron --> ApiT
    ApiT --> PgT
  end

  Cron -->|"HTTPS GET /drafts?consumed=false"| Api
  Cron -->|"POST mark-consumed (только решение редактора)"| Api
```

- **scribely** генерирует черновики: `RawItem → cluster → AI → Draft (ready_for_review)`.
- **theunum backend** периодически **тянет** unconsumed черновики (`consumed=false`).
- **mark-consumed не на sync.** Редактор жмёт Одобрить / Отклонить / Удалить из очереди — тогда POST mark-consumed, повторный GET `consumed=false` эти `draft_id` не отдаёт.
- **gRPC между зонами не используется** — только внутри Railway (`api`/`worker` → `rewrite`).
- UI `/drafts` (JWT rewriter/admin) и Export API — **разные контракты**, не смешивать.

```mermaid
sequenceDiagram
  participant W as worker scribely
  participant DB as Postgres scribely
  participant API as api scribely
  participant Cron as cron / sync theunum
  participant TDB as Postgres theunum
  participant Ed as редактор admin

  W->>DB: Draft ready_for_review
  Cron->>API: GET /drafts?consumed=false
  API->>DB: drafts без DraftExportLog
  API-->>Cron: items[] EN+RU
  Cron->>TDB: upsert QA (dedupe по draft.id)
  Note over Cron,API: sync НЕ вызывает mark-consumed
  Ed->>TDB: одобрить / отклонить / удалить
  Ed->>API: POST /mark-consumed
  API->>DB: DraftExportLog.consumed_at
```

---

## CORS: когда нужен

| Кто вызывает scribely | CORS | Защита |
|---|---|---|
| NestJS cron на VPS (`fetch` server-side) | **Не нужен** | Service token |
| Браузер admin.theunum.io → scribely напрямую | **Нужен** | Token + `CORS_ALLOWED_ORIGINS` |

Для cron достаточно service token. CORS включается опционально через env (см. ниже).

---

## Безопасность

Отдельный machine-to-machine секрет — **не** JWT и **не** `INTERNAL_SERVICE_TOKEN`:

| Переменная | Назначение |
|---|---|
| `INTERNAL_SERVICE_TOKEN` | только api/worker → rewrite (gRPC внутри Railway) |
| `JWT_SECRET` | логин rewriter/admin в UI scribely |
| **`THEUNUM_INTEGRATION_TOKEN`** | theunum backend → scribely Export API |

**Правила:**

- Генерация: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- Один секрет в Railway (`api`) и на VPS (`SCRIBELY_INTEGRATION_TOKEN`).
- Передача: `Authorization: Bearer <token>` (предпочтительно) или `X-Theunum-Service-Token: <token>`.
- Проверка: `secrets.compare_digest` — constant-time.
- Токен **не** в query string и **не** в URL.
- Prod: только HTTPS (`https://api-scribely-production.up.railway.app`).
- Токен **не** класть во frontend — только server-side cron/API route.

**HTTP-коды auth:**

| Ситуация | Код |
|---|---|
| `THEUNUM_INTEGRATION_TOKEN` не задан на `api` | **503** |
| Токен отсутствует или неверный | **401** |

---

## Переменные окружения

### api-scribely (Railway)

| Сервис | Переменная | Обязательно | Описание |
|---|---|---|---|
| `api` | `THEUNUM_INTEGRATION_TOKEN` | **Да** | Без него Export API → 503 |
| `api` | `CORS_ALLOWED_ORIGINS` | Нет | Через запятую; cron не нуждается |
| `api` | `DATABASE_URL`, `JWT_SECRET`, `INTERNAL_SERVICE_TOKEN`, `REWRITE_GRPC_ADDRESS` | Да | Без изменений |
| `rewrite` | `OPENROUTER_KEY_1..3` | Для AI | **Только** на rewrite, не на api |
| `worker` | shared DB + gRPC | Да | Пишет pipeline telemetry в AppSetting |

### api.theunum.io (VPS)

| Переменная | Обязательно | Описание |
|---|---|---|
| `SCRIBELY_BASE_URL` | **Да** | Prod: `https://api-scribely-production.up.railway.app` |
| `SCRIBELY_INTEGRATION_TOKEN` | **Да** | **Тот же** секрет, что `THEUNUM_INTEGRATION_TOKEN` |

---

## Деплой и миграция

После merge в GitHub Railway (если подключён к repo) деплоит **три** сервиса:

| Сервис | Зачем redeploy |
|---|---|
| `api` | Export API, `/status`, CORS |
| `worker` | запись `pipeline.last_error_*` в AppSetting |
| `rewrite` | классификация OpenRouter, `[reason=code]` в gRPC |

**Миграция `draft_export_log`:** на Railway сервис `api` при старте выполняет `alembic upgrade head` (см. `services/api/Dockerfile`). Локально:

```bash
alembic upgrade head
```

После первого деплоя добавить `THEUNUM_INTEGRATION_TOKEN` на `api` и **redeploy `api`**.

---

## HTTP API

**Auth (все endpoints):**

```http
Authorization: Bearer <THEUNUM_INTEGRATION_TOKEN>
```

или

```http
X-Theunum-Service-Token: <THEUNUM_INTEGRATION_TOKEN>
```

| Method | Path | Назначение |
|---|---|---|
| GET | `/drafts` | Список черновиков для выгрузки |
| GET | `/drafts/today` | То же, но **только созданные с UTC-00:00 сегодня** (`freshness=today` → `created_at`) |
| GET | `/drafts/{id}` | Полный черновик |
| POST | `/drafts/mark-consumed` | Batch: пометить «уже забрали» |
| POST | `/drafts/{id}/mark-consumed` | Один черновик |
| GET | `/status` | Диагностика пайплайна и OpenRouter |
| GET | `/export-schema` | **Схема всех фильтров** + текущие admin defaults (для фронта / cron builder) |

**Admin REST (JWT admin, не integration token):**

| Method | Path | Назначение |
|---|---|---|
| GET | `/admin/integration/export-settings` | Defaults + filters + unsupported (то же что export-schema, для админки) |
| PUT | `/admin/integration/export-settings` | Сохранить `default_freshness`, `default_max_age_hours`, `default_limit` |

---

## Справочник фильтров Export API (полный контракт для фронта / VPS)

Этот раздел — **единый источник правды** по всем параметрам списка черновиков, дефолтам админки и тому, **чего API не умеет**. Можно копировать в `api.theunum.io` / admin frontend.

### Base URL и auth

| | |
|---|---|
| **Prefix** | `/integrations/theunum/v1` |
| **Auth** | `Authorization: Bearer <THEUNUM_INTEGRATION_TOKEN>` **или** `X-Theunum-Service-Token: <token>` |
| **Content-Type** | `application/json` (для POST) |
| **401** | Нет header или неверный секрет |
| **503** | На scribely `api` не задан `THEUNUM_INTEGRATION_TOKEN` |

Integration token **не** передаётся в query string. JWT rewriter/admin **не** подходит.

### Какие эндпоинты принимают фильтры

| Method | Path | Query-фильтры | Body |
|---|---|---|---|
| `GET` | `/drafts` | **Все** (см. таблицы ниже) | — |
| `GET` | `/drafts/today` | Подмножество (см. ниже) | — |
| `GET` | `/drafts/{id}` | **Нет** | — |
| `GET` | `/status` | **Нет** | — |
| `POST` | `/drafts/{id}/mark-consumed` | **Нет** | `{ "theunum_reference_id"?: string }` |
| `POST` | `/drafts/mark-consumed` | **Нет** | `{ "items": [{ "draft_id", "theunum_reference_id"? }] }` |

---

## GET `/drafts` — все query-параметры

```http
GET /integrations/theunum/v1/drafts?consumed=false&freshness=today&limit=100
Authorization: Bearer <token>
```

### 1. Export / очередь theunum

| Параметр | Тип | Default | Допустимые значения | SQL / поле | Описание |
|---|---|---|---|---|---|
| `consumed` | `boolean` | `false` | `true`, `false` | `draft_export_log` (LEFT JOIN) | **`false`** — только черновики **без** строки в `draft_export_log` (ещё не забраны theunum). **`true`** — только уже помеченные `mark-consumed` (отладка, аудит повторной выгрузки) |

**Неявное правило:** при `consumed=false` theunum видит только то, что редактор ещё не одобрил / не отклонил / не удалил из очереди (`POST mark-consumed`).

### 2. Статус черновика в scribely

| Параметр | Тип | Default | Допустимые значения | SQL / поле | Описание |
|---|---|---|---|---|---|
| `status` | `string[]` | см. ниже | enum `DraftStatus` | `draft.status` | Фильтр по статусу. Повтор параметра: `?status=ready_for_review&status=needs_fix`. Один статус: `?status=published` |

**Default без `status` в URL:** `ready_for_review`, `needs_fix` — типичная export-очередь.

**Полный enum `DraftStatus`:**

| Значение | В export по умолчанию | Смысл |
|---|---|---|
| `ready_for_review` | ✅ | Готов к ревью rewriter |
| `needs_fix` | ✅ | Нужны правки, но всё равно отдаётся в export |
| `drafting` | ❌ | LLM ещё пишет |
| `published` | ❌ | Опубликован через UI scribely |
| `rejected` | ❌ | Отклонён rewriter |
| `snoozed` | ❌ | Отложен |
| `archived` | ❌ | Архив |
| `updated` | ❌ | Обновлён после publish |

Export API **не меняет** статус при `mark-consumed`. Статус `published` на scribely ≠ «забрали на VPS».

### 3. Свежесть очереди

| Параметр | Тип | Default | Диапазон / формат | SQL | Описание |
|---|---|---|---|---|---|
| `freshness` | enum | — | `today`, `48h` | оба → `created_at` | **`today`** — черновик **создан** с **UTC 00:00** текущих суток. **`48h`** — создан за последние 48 часов. Regen старой новости не попадает в cron/sync |
| `language` | enum | `all` | `ru`, `en`, `all` | проекция полей | **`ru`/`en`** — заполнена одна локаль, вторая пустые строки (контракт полей тот же). **`all`** — обе |
| `max_age_hours` | integer | — | `1` … `168` | `content_generated_at >= now−Nч` | Скользящее окно по дате последнего рерайта (опционально, AND с freshness) |
| `generated_since` | datetime ISO8601 | — | `2026-09-01T17:00:00Z` или без TZ (трактуется как UTC) | `content_generated_at >= generated_since` | Явная нижняя граница AI-даты |

**Комбинация:** `today` / `48h` режут **`created_at`**. `generated_since` / `max_age_hours` — **`content_generated_at`**. Вместе в SQL это **AND**.

Примеры:

| Query | Эффективный cutoff |
|---|---|
| `freshness=48h` + `max_age_hours=24` | создан за **48 ч** **и** AI-рерайт за **24 ч** |
| `freshness=48h` | черновик **создан** за последние 48 часов (UTC) |
| `freshness=today` + `generated_since=…` | создан с UTC 00:00 **и** AI-рерайт не раньше `generated_since` |
| только `freshness=today` | создан с UTC 00:00 сегодня |

**Приоритет query vs admin defaults:**

```
Любой из (freshness | max_age_hours | generated_since) в URL  →  source=query, admin игнорируется
Ни одного из трёх в URL                                         →  source=admin_default (если задано в AppSetting)
Admin тоже пусто                                                →  source=none, без фильтра по дате создания / AI
```

**422 Unprocessable Entity:**

| Причина | Пример |
|---|---|
| `freshness` не `today`/`48h` | `?freshness=7d` |
| `max_age_hours` вне 1–168 | `?max_age_hours=0` или `200` |
| `max_age_hours` не число | `?max_age_hours=abc` |

### 4. Прочие фильтры по датам

| Параметр | Тип | Default | Формат | SQL / поле | Описание |
|---|---|---|---|---|---|
| `since` | datetime ISO8601 | — | ISO8601 | `draft.updated_at >= since` | Любое изменение черновика: правка rewriter, compliance, regen metadata и т.д. **Ортогонален** `content_generated_at` — можно комбинировать |

### 5. Пагинация

| Параметр | Тип | Default | Диапазон | Описание |
|---|---|---|---|---|
| `limit` | integer | `50` | `1` … `100` | Размер страницы |
| `cursor` | UUID | — | `draft.id` с предыдущей страницы | Курсорная пагинация; значение = `next_cursor` из прошлого ответа |

**Сортировка (фиксированная, не настраивается):** `ORDER BY draft.content_generated_at DESC, draft.id DESC` (свежий AI-рерайт первым).

**Поведение cursor:** выбираются черновики **строго старше** cursor-draft по `(content_generated_at, id)` — следующая страница к более старым.

**Offset-пагинации (`page`, `offset`) нет.**

---

## GET `/drafts/today` — параметры

Шорткат: **внутри всегда** `freshness=today`. Admin defaults для freshness **не применяются**.

| Параметр | Default | Есть в `/drafts/today` |
|---|---|---|
| `consumed` | `false` | ✅ |
| `status` | `ready_for_review`, `needs_fix` | ✅ |
| `limit` | `50` | ✅ |
| `cursor` | — | ✅ |
| `freshness` | жёстко `today` | ❌ не передаётся |
| `max_age_hours` | — | ❌ |
| `generated_since` | — | ❌ |
| `since` | — | ❌ |

Эквивалент:

```http
GET /integrations/theunum/v1/drafts?consumed=false&freshness=today&limit=100
```

---

## Admin Settings — дефолты freshness (без query на VPS)

Настраивается в scribely: **Admin → Настройки пайплайна → «Export API — свежесть для VPS cron»**. Без редеплоя — следующий GET подхватит значение из Postgres.

| AppSetting key | UI-поле | Тип | Допустимые значения | Когда применяется |
|---|---|---|---|---|
| `integration.export.default_freshness` | Пресет | string | `""` (пусто), `today`, `48h` | Только `GET /drafts` **без** `freshness`, `max_age_hours`, `generated_since` |
| `integration.export.default_max_age_hours` | max_age_hours | integer | `1`–`168` или пусто | То же; комбинируется с default_freshness — **строже побеждает** |
| `integration.export.default_limit` | limit | integer | `1`–`100` или пусто | Когда VPS **не передаёт** `limit` (иначе API default 50) |

**REST scribely (JWT admin, не integration token):**

```http
GET  /admin/integration/export-settings
PUT  /admin/integration/export-settings
Content-Type: application/json

{"default_freshness": "today", "default_max_age_hours": 48, "default_limit": 100}
```

**Integration token (для cron builder / theunum backend):**

```http
GET /integrations/theunum/v1/export-schema
```

**HTML form (scribely UI):**

```http
POST /ui/admin/settings/export-freshness
Content-Type: application/x-www-form-urlencoded

default_freshness=today&default_max_age_hours=&default_limit=100
```

---

## `meta` в ответе `GET /drafts` и `/drafts/today`

Помимо pipeline-диагностики, echo применённых freshness-фильтров:

| Поле | Тип | Когда | Значения / смысл |
|---|---|---|---|
| `freshness_source` | string | всегда | `query` — из URL; `admin_default` — из AppSetting; `none` — freshness/AI-фильтров нет |
| `limit` | integer | всегда | Итоговый limit страницы |
| `limit_source` | string | всегда | `query` | `admin_default` | `api_default` (50) |
| `freshness` | string | если задан | `today`, `48h` |
| `max_age_hours` | integer | если задан | `1`–`168` |
| `content_generated_since` | string ISO8601 | если cutoff вычислен | Нижняя граница `content_generated_at` (`max_age_hours` / `generated_since`) |
| `created_since` | string ISO8601 | если `freshness=today` или `48h` | Нижняя граница `draft.created_at` (UTC midnight или сейчас − 48ч) |
| `pipeline_status` | string | всегда | `ok`, `degraded` |
| `reason_code` | string | всегда | см. [справочник reason_code](#meta-reason_code--полный-справочник) |
| `reason_message` | string | всегда | Локализованное пояснение |
| `checked_at` | string ISO8601 | всегда | Момент сборки meta |
| `undrafted_in_topic_clusters` | integer | всегда | Кластеры in_topic без Draft (сырьё в очереди worker) |
| `last_draft_created_at` | string \| null | всегда | `MAX(draft.created_at)` |

**Правило для cron:** если `items.length > 0`, то `reason_code` принудительно `ok` (есть что забирать), даже если пайплайн degraded.

**Тело ответа:**

```typescript
{
  items: IntegrationDraftExport[];  // всегда массив, never null
  next_cursor: string | null;       // draft UUID для следующей страницы
  has_more: boolean;
  meta: { /* см. выше */ };
}
```

---

## Поля каждого `item` (не query-фильтры, но нужны UI/маппингу)

`IntegrationDraftExport` = `DraftDetail` + export-поля. **Фильтровать по ним через GET нельзя** — только на стороне VPS после получения.

| Блок | Поля |
|---|---|
| Идентификация | `id`, `status`, `version`, `consumed_at`, `created_at`, `updated_at`, **`content_generated_at`** |
| Версия промпта | `prompt_version`: `{ id, label, created_at }` или `null` для старых черновиков без привязанной версии. `label` — редакторская метка из Scribely, например `v5 — editorial quality`. |
| Текст EN | `title_en`, `body_en`, `body_en_html`, `title_en_variants[]` |
| Текст RU | `title_ru`, `body_ru`, `body_ru_html`, `title_ru_variants[]` |
| SEO EN/RU | `seo_title_*`, `seo_description_*`, `slug_*`, `keywords_*`, `og_*`, `focus_keyphrase_*` |
| Качество | `compliance_notes[]`, `sensitive_hold`, `fact_conflict`, `similarity_score`, `sponsor_flag`, `press_release_flag`, `disclaimer_flag`, `needs_attention` (computed) |
| Теги/категория | `pending_tags`, `pending_category_slug`, `tag_ids`, `category_id` |
| Image brief | `image_brief`, `image_alt`, `image_mood`, `image_subjects`, `image_style`, `image_do_not`, `image_caption`, `image_source_suggestion`, `image_license_confirmed` |
| Источники | `sources[]`: `{ title, url, language, source_name, body, is_full_text }` — `body` = текст с ingestion (часто RSS-excerpt при `is_full_text=false`); `url`/`attribution_urls` без изменений |
| Прочее | `attribution_urls[]`, `handoff_note`, `rewrite_llm_model`, `rewrite_llm_key_alias` (`qwen`/`openai`/`anthropic`), `topic`, `assignee_user_id` |
| Токены LLM (на статью) | `llm_prompt_tokens`, `llm_completion_tokens`, `llm_total_tokens` — сумма enrich+rewrite последнего цикла |
| Время чтения | `reading_time_min_en`, `reading_time_min_ru` — целые минуты (~200 wpm); Unum кладёт в `Article.readingTimeMin` при promote |

**Формат текста:**

- `body_en` / `body_ru` — plain text, абзацы через `\n\n`; опционально блок
  `## Подзаголовок` между абзацами (одна строка, без другого текста в блоке)
- `body_en_html` / `body_ru_html` — HTML для CMS: `<p>…</p>` и при наличии
  markdown-H2 → `<h2>…</h2>` (экранирование включено; другой Markdown не
  интерпретируется)
- Отдельных полей «только EN» / «только RU» в API нет — обе локали в одном item

**Даты item:**

| Поле | Смысл | Связь с фильтрами |
|---|---|---|
| `content_generated_at` | Последний AI-рерайт/regen | Ось `max_age_hours` / `generated_since` |
| `created_at` | Создание Draft | Ось `freshness=today` / `48h` (cron и sync); сортировка Export — по `content_generated_at` |
| `updated_at` | Любое изменение | Фильтр `since` |
| `consumed_at` | Когда theunum вызвал mark-consumed | `null` = ещё в `consumed=false` |

---

## Неявные фильтры (всегда, без query)

| Правило | Детали |
|---|---|
| Integration auth | Без валидного token — 401/503, список не отдаётся |
| JOIN export log | `consumed=false` → `draft_export_log` отсутствует |
| Default statuses | Без `status` — только `ready_for_review` + `needs_fix` |
| Sort | Только `content_generated_at DESC, id DESC` |
| Limit cap | Max 100 items за запрос |
| Нет soft-delete filter | Архивные/rejected не попадают только если status не передан явно |

---

## Чего **НЕТ** в Export API (явный список)

Использовать **нельзя** — параметров не существует; нужна фильтрация на VPS или доработка scribely.

### Фильтры по контенту и метаданным

| Желаемое | Статус |
|---|---|
| По теме / topic slug / topic_id | ❌ нет (`topic` только в ответе) |
| По категории / `pending_category_slug` / `category_id` | ❌ нет |
| По тегам / `pending_tags` / `tag_ids` | ❌ nет |
| По языку (`language=ru\|en\|all`) | ✅ query — поля другой локали пустые; default `all` |
| По длине текста (`body_*` min/max символов) | ❌ нет |
| По `similarity_score` | ❌ нет |
| По compliance-флагам (`sensitive_hold`, `fact_conflict`, `sponsor_flag`, …) | ❌ нет |
| По `needs_attention` | ❌ нет |
| По `rewrite_llm_model` / `rewrite_llm_key_alias` | ❌ нет |
| По источнику RSS / `source_name` / домену URL | ❌ нет |
| Full-text search по title/body | ❌ нет |
| По `assignee_user_id` (rewriter) | ❌ нет |
| По `handoff_note` | ❌ нет |
| Только черновики с заполненной категорией | ❌ nет |

### Фильтры по датам (кроме документированных)

| Желаемое | Статус |
|---|---|
| `created_since` / `created_before` | ❌ нет (только cursor по `created_at`) |
| `updated_before` | ❌ nет |
| `content_generated_before` / upper bound | ❌ nет |
| `consumed_since` / фильтр по `consumed_at` | ❌ nет (только boolean `consumed`) |
| Timezone отличный от UTC для `today` | ❌ нет — `today` всегда **UTC midnight** |
| `freshness=24h` / `7d` / произвольный пресет | ❌ nет — только `today`, `48h` или `max_age_hours` |
| `freshness=week` / `month` | ❌ nет |

### Пагинация и сортировка

| Желаемое | Статус |
|---|---|
| `offset`, `page`, `skip` | ❌ nет |
| Сортировка по `updated_at`, `content_generated_at`, title | ❌ нет |
| `order=asc` (старые первыми) | ❌ нет (фиксировано DESC по AI-дате) |
| Произвольный `sort_by` | ❌ nет |

### Прочее

| Желаемое | Статус |
|---|---|
| GraphQL / bulk export by ids | ❌ nет |
| Webhook push от scribely | ❌ нет — только pull cron |
| PATCH/DELETE draft через integration | ❌ нет |
| Publish на theunum через integration | ❌ нет — отдельный flow VPS |
| Фильтр «только с `body_*_html`» | ❌ nет — html всегда генерируется на export |
| Include/exclude fields (sparse response) | ❌ nет — полный DraftDetail |
| `If-Modified-Since` / ETag | ❌ nет |
| Rate limit headers / quota API | ❌ nет (ограничение только `limit` ≤ 100) |

---

## TypeScript-типы (для admin / cron на theunum)

```typescript
type FreshnessPreset = "today" | "48h";

type DraftStatus =
  | "drafting"
  | "ready_for_review"
  | "needs_fix"
  | "published"
  | "rejected"
  | "snoozed"
  | "archived"
  | "updated";

type FreshnessSource = "query" | "admin_default" | "none";

/** GET /integrations/theunum/v1/drafts */
interface ExportDraftsQuery {
  consumed?: boolean;              // default false
  status?: DraftStatus | DraftStatus[];
  since?: string;                  // ISO8601 → draft.updated_at
  generated_since?: string;        // ISO8601 → draft.content_generated_at
  freshness?: FreshnessPreset;
  max_age_hours?: number;          // 1–168
  limit?: number;                  // 1–100, default 50
  cursor?: string;                 // draft UUID
}

/** GET /drafts/today */
interface ExportDraftsTodayQuery {
  consumed?: boolean;
  status?: DraftStatus | DraftStatus[];
  limit?: number;
  cursor?: string;
}

/** Admin defaults (scribely AppSetting) */
interface ExportFreshnessAdminDefaults {
  "integration.export.default_freshness": "" | FreshnessPreset;
  "integration.export.default_max_age_hours": number | null;
}

interface ExportListMeta {
  freshness_source: FreshnessSource;
  freshness?: FreshnessPreset;
  max_age_hours?: number;
  content_generated_since?: string;
  pipeline_status: "ok" | "degraded";
  reason_code: string;
  reason_message: string;
  checked_at: string;
  undrafted_in_topic_clusters: number;
  last_draft_created_at: string | null;
}

interface ExportDraftListResponse {
  items: IntegrationDraftExport[];
  next_cursor: string | null;
  has_more: boolean;
  meta: ExportListMeta;
}
```

---

## Готовые URL для cron (копипаст)

```http
# Сегодня за сегодня (явно, без admin)
GET /integrations/theunum/v1/drafts/today?consumed=false&limit=100

# То же через /drafts
GET /integrations/theunum/v1/drafts?consumed=false&freshness=today&limit=100

# Не старше 2 суток
GET /integrations/theunum/v1/drafts?consumed=false&freshness=48h&limit=100

# Свой порог 24 часа
GET /integrations/theunum/v1/drafts?consumed=false&max_age_hours=24&limit=100

# Явная дата (редко на VPS)
GET /integrations/theunum/v1/drafts?consumed=false&generated_since=2026-09-01T00:00:00Z&limit=100

# Без freshness в URL — дефолт из Admin Settings (рекомендуется для prod)
GET /integrations/theunum/v1/drafts?consumed=false&limit=100

# Только needs_fix (отладка)
GET /integrations/theunum/v1/drafts?consumed=false&status=needs_fix&limit=50

# Инкремент по updated_at (не по AI-дате)
GET /integrations/theunum/v1/drafts?consumed=false&since=2026-09-01T12:00:00Z&limit=50

# Пагинация
GET /integrations/theunum/v1/drafts?consumed=false&limit=100&cursor=<uuid>
```

### Ответ (пример)

```json
{
  "items": [],
  "next_cursor": null,
  "has_more": false,
  "meta": {
    "freshness_source": "admin_default",
    "freshness": "today",
    "content_generated_since": "2026-09-01T00:00:00+00:00",
    "pipeline_status": "ok",
    "reason_code": "queue_empty",
    "reason_message": "Нет новых unconsumed черновиков — это норма.",
    "checked_at": "2026-09-01T12:00:00+00:00",
    "undrafted_in_topic_clusters": 12,
    "last_draft_created_at": "2026-09-01T11:45:00+00:00"
  }
}
```

**Правила cron:**

- HTTP **200** даже при пустой очереди или `pipeline_degraded`.
- `items` **всегда массив**, никогда `null`.
- Если `items` не пуст — `meta.reason_code` = `ok`.
- При пустом `items` — **не вызывать** mark-consumed.
- `if (meta.reason_code !== 'queue_empty' && meta.reason_code !== 'generation_outside_hours')` при пустом списке → alert/log.

---

## GET `/drafts/{id}`

Полный черновик. Payload = `DraftDetail` из UI API + поле `consumed_at`.

**Один черновик = EN + RU в одном JSON** (обе версии публикуются вместе):

| Блок | Поля |
|---|---|
| Идентификация | `id`, `status`, `version`, `consumed_at`, `created_at`, `updated_at`, **`content_generated_at`** |
| Текст EN | `title_en`, `body_en`, `body_en_html`, `title_en_variants[]` |
| Текст RU | `title_ru`, `body_ru`, `body_ru_html`, `title_ru_variants[]` |

**Формат текста:**

- `body_en` / `body_ru` — plain text, абзацы через `\n\n`; опционально
  `## Подзаголовок` отдельным блоком между абзацами.
- `body_en_html` / `body_ru_html` — готовый HTML для CMS: `<p>…</p>` и
  `<h2>…</h2>` из строк `## …` (экранирование включено).
- Другой Markdown, TipTap JSON и inline-HTML в `body_*` **не** используются.
| SEO EN | `seo_title_en`, `seo_description_en`, `slug_en`, `keywords_en`, `og_*`, `focus_keyphrase_en` |
| SEO RU | `seo_title_ru`, `seo_description_ru`, `slug_ru`, `keywords_ru`, … |
| Качество | `compliance_notes`, `sensitive_hold`, `fact_conflict`, `similarity_score`, флаги sponsor/press_release/disclaimer |
| Теги/категория | `pending_tags`, `pending_category_slug`, `tag_ids`, `category_id` |

**Категория сайта (`pending_category_slug`)** — slug из **Postgres** (`tag_category_cache`, sync с theunum.io раз в сутки). Не хардкод в scribely.

| Источник | Как обновляется |
|---|---|
| `tag_category_cache` | Worker: `GET {THEUNUM_API_BASE_URL}/api/v1/categories?locale=en` + `?locale=ru` раз в **24 ч** |
| Admin | `POST /admin/site-categories/sync` — ручной sync |
| Bootstrap | Если таблица пуста — seed из дефолтов до первого sync |

Ожидаемый JSON theunum (на каждый locale): `{"items": [{"id", "slug", "name"}]}` — scribely мержит EN+RU в `name_en`/`name_ru`. Новые категории на сайте → upsert; исчезнувшие → `is_active=false`.

Fallback slug (обычно «мир»): AppSetting `site_category.fallback_slug` (default `world`).

На VPS маппить `pending_category_slug` → id категории в CMS (можно брать `id` из Export, если scribely прокинет `category_id` после sync — пока только slug в `pending_category_slug`).

| Image brief | `image_brief`, `image_alt`, `image_mood`, … |
| Источники | `sources[]`: `{ title, url, language, source_name, body, is_full_text }` — `body` = текст с ingestion (часто RSS-excerpt при `is_full_text=false`); `url`/`attribution_urls` без изменений |
| Прочее | `attribution_urls`, `handoff_note`, `rewrite_llm_model`, `rewrite_llm_key_alias` |

**Даты:**

| Поле | Смысл |
|---|---|
| `created_at` | Когда черновик впервые создан в scribely — **ось freshness `today`/`48h` для cron и sync** |
| `updated_at` | Любое последнее изменение (regen, правка, compliance) |
| `content_generated_at` | Когда последний раз LLM переписал текст (dispatch или regen) — только для `max_age_hours` / `generated_since` |

Пример cron **«созданные сегодня»** (UTC midnight, `created_at`):

```http
GET /integrations/theunum/v1/drafts/today?consumed=false&limit=100
```

Пример **созданные за последние 48 часов** (`draft.created_at`):

```http
GET /integrations/theunum/v1/drafts?consumed=false&freshness=48h&limit=100
```

Явная дата AI-рерайта (если нужна отдельно от даты создания):

```http
GET /integrations/theunum/v1/drafts?consumed=false&generated_since=2026-09-01T17:00:00Z
```

Отдельных запросов «только EN» / «только RU» нет.

---

## POST mark-consumed

### Один черновик

```http
POST /integrations/theunum/v1/drafts/{draft_id}/mark-consumed
Content-Type: application/json

{ "theunum_reference_id": "optional-id-on-vps" }
```

### Batch (рекомендуется для cron)

```http
POST /integrations/theunum/v1/drafts/mark-consumed
Content-Type: application/json

{
  "items": [
    { "draft_id": "uuid", "theunum_reference_id": "optional" }
  ]
}
```

**Ответ:**

```json
{ "marked": 1, "draft_ids": ["uuid"] }
```

**Поведение:**

- Upsert в `draft_export_log`: `draft_id`, `consumed_at`, `theunum_reference_id`, `trace_id`.
- **Идемпотентно** — повторный POST с тем же `draft_id` → 200 OK.
- `items: []` в batch → 200 OK, `marked: 0` (no-op).
- После пометки черновик **исчезает** из `GET ...?consumed=false`.
- `AuditLog`: `action=theunum_consumed`, `source=integration_api`.
- **`Draft.status` не меняется** — export/consumed ≠ publish в scribely UI.

---

## Актуальная тема (manual dispatch)

Mutex rewrite-режимов и ручной выбор трендов из **своих RSS** Scribely.
Подробности: `docs/Режим_Curated_Dispatch_Черновик.md`.

| Method | Path | Назначение |
|--------|------|------------|
| GET/PUT | `/pipeline/dispatch-mode` | `auto` \| `manual` (без двойной LLM-нагрузки) |
| GET | `/pipeline/active-topics` | Снимок трендов + `material_count` / `source_count` |
| POST | `/pipeline/active-topics/rebuild` | Пересобрать снимок сейчас |
| POST | `/pipeline/theme-rewrite` | Поставить тему в очередь (409 если mode=auto) |
| GET/DELETE | `/pipeline/theme-rewrite` | Список / cancel queued jobs |

**Push в Unum (worker):**
- job `in_flight` / `done` / `failed` → `POST …/webhooks/scribely/theme-rewrite`
  → AdminRealtime `scribely.theme_rewrite`
- любой новый Draft (`auto`/`manual`) → `POST …/webhooks/scribely/drafts`
  → sync в QA + AdminRealtime `scribely.draft.ready` (список без ручного Sync)

Auth: Bearer `THEUNUM_API_TOKEN` или `THEUNUM_INTEGRATION_TOKEN`.

В карточках Export (`GET /drafts`) поля:

- `generation_mode`: `auto` \| `manual`
- `generation_meta`: JSON (topic/job ids для manual)

Фильтр: `GET /drafts?generation_mode=manual`.

---

## GET `/status`

Отдельный endpoint для мониторинга (можно вызывать раз в N минут вместо чтения `meta` из GET drafts).

```http
GET /integrations/theunum/v1/status
Authorization: Bearer <token>
```

**Пример ответа:**

```json
{
  "pipeline_status": "degraded",
  "reason_code": "openrouter_payment_required",
  "reason_message": "OpenRouter: закончились credits — пополните баланс или проверьте ключи. (all OpenRouter keys exhausted: …)",
  "checked_at": "2026-09-01T12:00:00+00:00",
  "stages": {
    "poll_enabled": true,
    "dispatch_enabled": true,
    "rewrite_reachable": true
  },
  "queue": {
    "unconsumed_drafts": 0,
    "undrafted_in_topic_clusters": 47,
    "last_draft_created_at": "2026-09-01T11:45:00+00:00",
    "last_dispatch_at": "2026-09-01T11:30:00+00:00",
    "last_dispatch_dispatched": 0,
    "last_dispatch_failed": 3
  },
  "openrouter": {
    "keys_configured": 3,
    "last_error_code": "openrouter_payment_required",
    "last_error_message": "[reason=openrouter_payment_required] all OpenRouter keys exhausted: …",
    "last_error_at": "2026-09-01T11:30:05+00:00",
    "key_usage": [
      { "key_alias": "key_1", "model": "openai/gpt-oss-20b:free", "usage_count": 120, "error_count": 5 }
    ]
  },
  "llm_tokens": {
    "prompt_tokens": 1250000,
    "completion_tokens": 890000,
    "total_tokens": 2140000,
    "calls": 412
  }
}
```

**Токены:**

| Где | Поля | Смысл |
|---|---|---|
| Каждый draft (Export item) | `llm_prompt_tokens`, `llm_completion_tokens`, `llm_total_tokens` | Сумма enrich+rewrite **последнего** цикла генерации этой статьи |
| `GET /status` и `meta` списка | `llm_tokens.{prompt,completion,total}_tokens`, `calls` | **Накопительный** lifetime-счётчик по всем успешным LLM-вызовам (AppSetting) |

---

## meta.reason_code — полный справочник

| `reason_code` | Когда | Действие cron на VPS |
|---|---|---|
| `ok` | Есть items или пайплайн штатен | Забирать / продолжать |
| `queue_empty` | Нечего забирать, очередь пуста | **Exit quietly**, без alert |
| `pipeline_degraded` | Сырьё есть, черновики не создаются, код ошибки не детализирован | **Alert** |
| `openrouter_payment_required` | HTTP 402, insufficient credits | **Alert**, пополнить ключи |
| `openrouter_rate_limited` | HTTP 429, rate limit | **Alert**, подождать/ключи |
| `openrouter_keys_exhausted` | Все 3 ключа отвалились | **Alert** |
| `openrouter_auth_failed` | HTTP 401/403, invalid API key | **Alert**, проверить `OPENROUTER_KEY_*` |
| `openrouter_no_keys_configured` | Ключи пустые в env rewrite | **Alert** |
| `dispatch_disabled` | `pipeline.dispatch_enabled=false` | Info/alert |
| `generation_outside_hours` | Вне окна генерации (будни 08:00–17:00 Europe/Minsk по умолчанию; выходные — ручной режим); сырьё есть, черновики намеренно не создаются | **Exit quietly**, без alert (как `queue_empty`) |
| `rewrite_unavailable` | gRPC rewrite не отвечает | **Alert**, Railway |
| `ingestion_disabled` | `pipeline.poll_enabled=false`, нет новых кластеров | Info |
| `drafts_stuck_drafting` | Черновики есть, но застряли в `drafting` (>10 мин) и не попадают в Export | **Alert**, рестарт worker / compliance |
| `worker_stale` | Worker не обновлял heartbeat >5 мин (Crashed/Killed/завис) | **Alert**, Railway service `worker` |

---

## Pipeline telemetry (OpenRouter → worker → AppSetting)

Ошибки OpenRouter сохраняются в Postgres (`app_settings`) и отдаются через `/status` и `meta`.

### Цепочка классификации

```
OpenRouter HTTP 402/429/401…
  → OpenRouterError(code=openrouter_*)
  → rotation → AllKeysExhaustedError(code=…)
  → rewrite gRPC: [reason=openrouter_payment_required] all OpenRouter keys exhausted: …
  → worker run_dispatch_cycle() → record_dispatch_cycle_result()
  → AppSetting pipeline.last_error_*
  → api build_pipeline_status() → /status и meta
```

**Маппинг OpenRouter → код:**

| Сигнал | `pipeline.last_error_code` |
|---|---|
| HTTP 402, insufficient credits, billing | `openrouter_payment_required` |
| HTTP 429, rate limit | `openrouter_rate_limited` |
| HTTP 401/403, invalid api key | `openrouter_auth_failed` |
| Все ключи исчерпаны | `openrouter_keys_exhausted` |
| timeout / 5xx / connect | `openrouter_keys_exhausted` |

### Ключи AppSetting

| Key | Пример | Кто пишет |
|---|---|---|
| `pipeline.last_error_code` | `openrouter_payment_required` | worker |
| `pipeline.last_error_message` | текст gRPC/OpenRouter | worker |
| `pipeline.last_error_at` | ISO8601 | worker |
| `pipeline.last_dispatch_at` | ISO8601 | worker |
| `pipeline.last_dispatch_dispatched` | `0` | worker |
| `pipeline.last_dispatch_failed` | `3` | worker |
| `openrouter.keys_configured` | `3` | rewrite при старте |

При **успешном** dispatch (`dispatched > 0`) worker сбрасывает `pipeline.last_error_code` → `ok`.

**Проверка в БД:**

```sql
SELECT key, value FROM app_settings
WHERE key LIKE 'pipeline.%' OR key = 'openrouter.keys_configured';
```

---

## Cron на VPS (полный псевдокод)

```typescript
const headers = {
  Authorization: `Bearer ${SCRIBELY_INTEGRATION_TOKEN}`,
  "Content-Type": "application/json",
};

async function syncDraftsFromScribely() {
  let cursor: string | null = null;

  do {
    const url = new URL(`${SCRIBELY_BASE_URL}/integrations/theunum/v1/drafts`);
    url.searchParams.set("limit", "50");
    url.searchParams.set("consumed", "false");
    if (cursor) url.searchParams.set("cursor", cursor);

    const resp = await fetch(url, { headers });
    if (resp.status === 401) {
      await alertOps({ code: "auth_failed", message: "Invalid SCRIBELY_INTEGRATION_TOKEN" });
      return;
    }
    if (!resp.ok) {
      await alertOps({ code: "scribely_http_error", message: `${resp.status}` });
      return;
    }

    const { items, meta, next_cursor, has_more } = await resp.json();

    if (!items?.length) {
      if (
        meta.reason_code !== "queue_empty" &&
        meta.reason_code !== "generation_outside_hours"
      ) {
        await alertOps({
          code: meta.reason_code,
          message: meta.reason_message,
          undrafted: meta.undrafted_in_topic_clusters,
        });
      }
      return;
    }

    for (const draft of items) {
      await upsertQaDraft(draft); // unique index по scribely_draft_id
    }
    // mark-consumed — только когда редактор одобрил / отклонил / удалил из очереди

    cursor = has_more ? next_cursor : null;
  } while (cursor);
}

// Опционально: отдельный мониторинг раз в N минут
async function checkScribelyPipeline() {
  const resp = await fetch(`${SCRIBELY_BASE_URL}/integrations/theunum/v1/status`, { headers });
  const status = await resp.json();
  if (status.pipeline_status === "degraded") {
    await alertOps({ code: status.reason_code, message: status.reason_message });
  }
}
```

### Idempotency (два уровня)

| Уровень | Механизм |
|---|---|
| scribely | `draft_export_log` + `consumed=false` в GET |
| VPS | unique index по `scribely_draft_id` — если mark-consumed не дошёл, дубликаты локально не плодятся |

### Retry

- 5xx / timeout на GET — exponential backoff.
- 401 — alert, не ретраить бесконечно.
- mark-consumed **идемпотентен** — безопасно ретраить.

---

## Гарантии

- **Пустая очередь — не ошибка:** `items: []`, HTTP 200; cron выходит без mark-consumed.
- **At-least-once delivery:** если cron упал до mark-consumed, повторный GET может отдать тот же draft; VPS dedupe по `scribely_draft_id`.
- **Export ≠ publish:** mark-consumed не меняет `Draft.status` в scribely.
- **since + cursor** — для больших очередей и инкрементального cron.

---

## Что НЕ делать

- Не открывать gRPC rewrite наружу.
- Не использовать JWT rewriter/admin для cron.
- Не класть integration token во frontend theunum.
- Не менять `Draft.status` на `published` при export.
- Не передавать token в query string.

---

## Проверка (curl)

```bash
export TOKEN="<THEUNUM_INTEGRATION_TOKEN>"
export BASE="https://api-scribely-production.up.railway.app"

# 401 без токена
curl -s -o /dev/null -w "%{http_code}\n" "$BASE/integrations/theunum/v1/drafts"

# Список (503 если TOKEN не задан на api)
curl -s -H "Authorization: Bearer $TOKEN" \
  "$BASE/integrations/theunum/v1/drafts" | jq .

# Статус пайплайна
curl -s -H "Authorization: Bearer $TOKEN" \
  "$BASE/integrations/theunum/v1/status" | jq .

# mark-consumed (пример)
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"items":[{"draft_id":"<uuid>","theunum_reference_id":"qa-1"}]}' \
  "$BASE/integrations/theunum/v1/drafts/mark-consumed" | jq .
```

**Локально:** `http://localhost:8000` (или другой порт), token из `.env` → `THEUNUM_INTEGRATION_TOKEN`.

---

## Тест-план (scribely)

| # | Проверка |
|---|---|
| 1 | curl без токена → 401 |
| 2 | curl с токеном → 200, список drafts |
| 3 | Пустая очередь → `items: []`, HTTP 200 |
| 4 | mark-consumed → draft не в `consumed=false` |
| 5 | Bulk mark-consumed → все исчезают из списка |
| 6 | `items=[]` + `reason_code=queue_empty` → cron exit без alert |
| 7 | `items=[]` + `openrouter_payment_required` → alert |
| 8 | GET `/status` → те же коды, `openrouter.key_usage` |
| 9 | Cron с VPS → черновик в QA-таблице theunum |
| 10 | CORS (если включён): OPTIONS из admin.theunum.io → 200 |

Автотесты: `services/api/tests/test_integration_theunum.py`, `test_integration_reasons.py`, `services/worker/tests/test_pipeline_telemetry.py`.

---

## Сторона VPS (api.theunum.io) — вне этого репо

1. Env: `SCRIBELY_BASE_URL`, `SCRIBELY_INTEGRATION_TOKEN`.
2. NestJS `@Cron` или system cron → код выше.
3. Таблица QA с unique index по `scribely_draft_id`.
4. Alerting при `meta.reason_code` не из `{queue_empty, generation_outside_hours}`.

Publish на theunum.io и CreateTag/EnsureCategory — **отдельный flow**, не часть Export API scribely.
