# Spec: active-topics

## ADDED Requirements

### Requirement: Hourly snapshots from own RSS

While `dispatch.mode` is `manual`, the worker SHALL build an active-topic
snapshot at the start of each hour between 08:00 and 20:00 Europe/Minsk from
Scribely's own `RawItem`/`NewsCluster` data only (no external analytics APIs).

The default lookback window SHALL be 6 hours. Topics below
`dispatch.active_topics_min_materials` (default 3) or
`dispatch.active_topics_min_sources` (default 2) SHALL be omitted.

Each snapshot item SHALL include title, material_count, source_count, score,
and member_refs sufficient to regenerate source bodies for rewrite.

#### Scenario: API lists latest snapshot

- **WHEN** Unum calls `GET /integrations/theunum/v1/pipeline/active-topics`
- **THEN** the response includes `built_at`, `window_hours`, and `items[]` with
  counts from the latest active snapshot

#### Scenario: Manual rebuild

- **WHEN** Unum calls `POST /integrations/theunum/v1/pipeline/active-topics/rebuild`
- **THEN** a new snapshot is built immediately from the current window
