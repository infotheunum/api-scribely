## ADDED Requirements

### Requirement: Dispatch SHALL quarantine editorial near-duplicates of recent drafts

Before Enrich/Rewrite, dispatch MUST compare the candidate cluster embedding
to embeddings of clusters that already have a Draft within the configured
lookback window. When similarity meets the threshold and the feature is
enabled, the candidate MUST be quarantined with reason
`editorial_near_duplicate` and MUST NOT call RewriteCluster.

#### Scenario: Second angle of same story is stopped

- **WHEN** candidate cluster embedding cosine vs a drafted cluster embedding
  is ≥ `dispatch.editorial_near_dup_threshold`
- **AND** that draft's cluster is within `dispatch.editorial_near_dup_hours`
- **AND** `dispatch.editorial_near_dup_enabled` is true
- **THEN** the candidate is quarantined as `editorial_near_duplicate`
- **AND** no Enrich/Rewrite RPCs are issued for that candidate in the cycle
