# Proposal: rewrite audit P2 — structure, typography, SEO

## Why

Аудит E01/E03/E04/L07/E07: слабый лид без цифры, монолитные абзацы,
англосаксонский формат сумм в RU, дыры в SEO-метаданных.

## What Changes

- RU money typography post-process (`$1,600` → `$1 600`).
- Advisory: lead без цифры при наличии цифр в источнике; structure
  (моноблок / слишком длинные абзацы).
- `seo_review`: OG sync, slug format, seo_title≈H1 overlong.
- Prompt v31 DRAFT appendix (structure/lead/H2-as-`##`/typography/SEO).

## Non-goals

- HTML `<h2>` в Export (только prompt `##` до готовности Unum).
- Tables / full Markdown.
- Critical hard-fail на structure (только warning).
