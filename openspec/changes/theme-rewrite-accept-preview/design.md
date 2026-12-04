# Design: theme-rewrite-accept-preview

## Approach

Зеркало `skip`/`retry` на M2M API. Логика в `libs/common/theme_accept.py`, чтобы
api-сервис не тянул worker.

1. Preconditions: manual mode, job `failed`, non-empty body в preview, `cluster_id`,
   нет `draft_id`, не dismissed skip.
2. Создать `Draft` (`DRAFTING`, `generation_mode=manual`) из title/body preview;
   минимальный slug из title; `generation_meta.accepted_from_preview=true`.
3. Job → `DONE` + `draft_id`; preview оставить; topic остаётся PICKED.
4. `notify_theme_rewrite` + `notify_draft_ready`.

## Error codes

- `409 mode_is_auto`
- `409 theme_job_not_failed` / `theme_job_no_preview` / `theme_job_no_cluster` /
  `theme_job_already_has_draft` / `theme_job_dismissed`
- `404 theme_job_not_found`
- `422 job_id_or_active_topic_id_required`
