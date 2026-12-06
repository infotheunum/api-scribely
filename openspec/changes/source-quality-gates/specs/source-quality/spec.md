# source-quality

## ADDED Requirements

### Requirement: Ingest fetches full text beyond TIER_1

The poller SHALL fetch article HTML when the RSS body is summary-only or
shorter than the source minimum (default `THEME_MIN_SOURCE_CHARS`), for any
`Source.tier`. `Source.config.always_fetch` SHALL force fetch;
`skip_rss_body` SHALL ignore RSS summary; `min_body_chars` SHALL override the
floor. Withheld pages SHALL NOT be stored as RawItem bodies.

#### Scenario: Short TIER_2 teaser is fetched

- **WHEN** a TIER_2 RSS entry has a short summary
- **THEN** the poller fetches the page and stores `is_full_text=true` when text
  is extracted

### Requirement: Rewrite uses top ranked members

Auto and theme rewrite SHALL pass at most three `SourceRef` items, ranked by
full-text flag, body length, then source tier (better tier first).

#### Scenario: Cluster with many thin members

- **WHEN** a cluster has more than three raw items
- **THEN** only the top three by the rank key are sent to Enrich/Rewrite

### Requirement: Incomplete or withheld sources are not rewritten

Dispatch SHALL quarantine clusters whose combined source text looks incomplete
(paywall / continue-reading markers) or is still too thin after fetch.
Theme materialize SHALL fail with a stable reason instead of rewriting a lede.

#### Scenario: Continue-reading body

- **WHEN** source body contains an incomplete marker and is under a full article
- **THEN** auto dispatch quarantines and does not call RewriteCluster
