# Spec: export-generation-mode

## ADDED Requirements

### Requirement: Export exposes generation_mode

Export draft payloads SHALL include `generation_mode` (`auto` or `manual`) and
MAY include `generation_meta`.

`GET /integrations/theunum/v1/drafts` SHALL accept optional query
`generation_mode` to filter results.

Auto-created drafts SHALL store `generation_mode=auto`.
