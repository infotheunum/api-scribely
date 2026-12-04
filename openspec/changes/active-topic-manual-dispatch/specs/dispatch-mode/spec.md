# Spec: dispatch-mode mutex

## ADDED Requirements

### Requirement: Exclusive rewrite mode

The system SHALL expose AppSetting `dispatch.mode` with values `auto` and
`manual` (default `auto`).

When `dispatch.mode` is `auto`, the worker SHALL run auto cluster dispatch
Enrich/Rewrite and SHALL NOT run theme-rewrite LLM ticks. The worker SHALL
still run the hourly active-topic Trends rebuild (once per hour) so the
editorial list stays fresh while auto drafts continue.

When `dispatch.mode` is `manual`, the worker SHALL NOT create drafts via
`run_dispatch_cycle` auto selection and SHALL run active-topic hourly builds
and theme-rewrite queue processing.

#### Scenario: Manual mode skips auto dispatch

- **WHEN** `dispatch.mode` is `manual` and `run_dispatch_cycle` runs
- **THEN** no EnrichCluster/RewriteCluster calls are made for auto-selected
  clusters and no new `generation_mode=auto` drafts are created in that tick

#### Scenario: Auto mode skips theme rewrite

- **WHEN** `dispatch.mode` is `auto` and the theme-rewrite tick runs
- **THEN** no queued theme jobs are taken into Enrich/Rewrite

### Requirement: Mode API

The system SHALL provide M2M `GET` and `PUT /integrations/theunum/v1/pipeline/dispatch-mode`.

`PUT` with `manual` → `auto` SHALL cancel all `theme_rewrite_job` rows in
`queued` status.

`POST /pipeline/theme-rewrite` SHALL return HTTP 409 when mode is `auto`.
