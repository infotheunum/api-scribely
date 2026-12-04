# Spec: theme-rewrite (delta)

## ADDED Requirements

### Requirement: Editor MAY accept failed rewrite preview into a Draft

When `dispatch.mode` is `manual` and a `theme_rewrite_job` is `failed` with a
non-empty `result_preview` body and an existing `cluster_id`,
`POST /integrations/theunum/v1/pipeline/theme-rewrite/accept` SHALL create a
Draft from the preview titles/bodies without calling the LLM rewrite path.

The job SHALL become `done` with `draft_id` set. The active topic SHALL remain
`PICKED`. The API SHALL notify Unum via the existing theme-rewrite and
draft-ready webhooks.

List and webhook payloads for failed jobs with accept-eligible preview SHALL
include `can_accept: true`.

#### Scenario: Accept short body preview

- **WHEN** a failed job has `result_preview.body_ru` shorter than the rewrite
  schema floor and a `cluster_id`
- **THEN** accept creates a Draft with that body and returns `status=done`

#### Scenario: Reject without cluster

- **WHEN** the failed job has preview but `cluster_id` is null
- **THEN** the API responds 409 `theme_job_no_cluster` and creates no Draft
