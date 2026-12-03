# Spec: theme-rewrite

## ADDED Requirements

### Requirement: Queue theme rewrite from active topic

When `dispatch.mode` is `manual`, `POST /integrations/theunum/v1/pipeline/theme-rewrite`
with `active_topic_id` SHALL enqueue a `theme_rewrite_job`.

The worker SHALL process queued jobs via Enrich+Rewrite using member materials
from the snapshot and SHALL persist a Draft with `generation_mode=manual` and
`generation_meta` referencing the topic/job.

Theme rewrite SHALL respect the same daily and hourly draft caps as auto
dispatch.

#### Scenario: Successful pick produces manual draft

- **WHEN** a valid active topic is queued and the theme tick runs successfully
- **THEN** a Draft exists with `generation_mode=manual`

#### Scenario: Reject when auto mode

- **WHEN** mode is `auto` and Unum POSTs theme-rewrite
- **THEN** the API responds 409 and no job is created
