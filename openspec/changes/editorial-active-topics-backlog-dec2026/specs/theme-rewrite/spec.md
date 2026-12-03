# theme-rewrite (delta)

## ADDED Requirements

### Requirement: Theme rewrite bounds source volume for latency
Theme materialization MUST apply a configurable upper bound on how many
source articles are fetched/fulltexted into the rewrite cluster, preferring
higher tier and longer bodies, without dropping below editorial
`min_sources` when available.

#### Scenario: Cap applied
- **WHEN** a topic has more member refs than `dispatch.theme_max_sources`
- **AND** a theme job materializes the cluster
- **THEN** at most `theme_max_sources` articles are included
- **AND** selection prefers higher `Source.tier` and longer body/fulltext

### Requirement: Stage timing is observable
Theme rewrite MUST log or persist stage durations for fulltext, enrich,
and rewrite so operators can compare latency scenarios.

#### Scenario: Job completes
- **WHEN** a theme job finishes (`done` or `failed` after stages started)
- **THEN** stage timings are available in logs and/or `generation_meta` /
  job error context

### Requirement: Long-form rewrites use H2 when content warrants
Rewrite prompts and post-process MUST support meaningful `##` / `<h2>`
sectioning for long materials and MUST NOT force H2 into short briefs.

#### Scenario: Long article
- **WHEN** rewritten body length is above the long-form threshold
- **THEN** the model instructions require at least one H2 separating
  major sections when the story has multiple beats

#### Scenario: Short brief
- **WHEN** the story is a short brief
- **THEN** the system MUST NOT require artificial H2/lists/tables
