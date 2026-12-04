# Proposal: theme-rewrite-accept-preview

## Why

Редактор в Queue видит `result_preview` у failed theme-job. Если текст нормальный
(например body чуть короче 1500), повторная LLM-генерация не нужна — нужно принять
preview в работу как обычный AI-черновик.

## What Changes

- `POST /integrations/theunum/v1/pipeline/theme-rewrite/accept` создаёт Draft из
  `result_preview`, переводит job в `done`, шлёт webhooks.
- В list/webhook появляется `can_accept`.
- Unum Admin: кнопка «Забрать в работу» (отдельные PR в nest/admin).

## Non-goals

- Не обходить quality gate для обычного rewrite path.
- Не promote в Article — только Scribely Draft → Unum `imported`.
- Не дописывать SEO/tags автоматически (редактор в QA).

## Capabilities

- `theme-rewrite`: accept failed preview
