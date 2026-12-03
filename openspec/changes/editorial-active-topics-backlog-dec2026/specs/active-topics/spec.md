# active-topics (delta)

## ADDED Requirements

### Requirement: Failed theme work can return a topic to the pick list
The system SHALL allow an editor to restore an `ActiveTopicSnapshot` to
`ACTIVE` after a related `ThemeRewriteJob` ends in `failed` or
`cancelled`, so the topic reappears in `GET …/active-topics`.

#### Scenario: Return after failed generation
- **WHEN** a theme job for topic T is `failed` or `cancelled`
- **AND** the client requests return-to-list for T (dedicated endpoint or
  documented M2M action)
- **THEN** T status becomes `ACTIVE`
- **AND** T is visible in the next active-topics list response
- **AND** a subsequent claim/enqueue for T is allowed subject to
  same-story rules against *other* picked topics

### Requirement: Retry generation without restoring siblings incorrectly
The system SHALL support re-enqueue of theme-rewrite for a topic that
remains `PICKED` after a failed job, creating a new job without
requiring a new trend card.

#### Scenario: Retry failed job
- **WHEN** the latest job for topic T is `failed`
- **AND** the client requests retry for T
- **THEN** a new `ThemeRewriteJob` is created in `queued`
- **AND** T stays `PICKED` (hidden from the pick list)

### Requirement: Active topic card title is Russian
When building active-topic snapshots (hourly or manual rebuild), the
system SHALL set `ActiveTopicSnapshot.title` to a Russian headline that
preserves the news meaning, company names, and financial tickers.

#### Scenario: English source title becomes Russian card title
- **WHEN** the best source title for a group is English (or non-RU)
- **AND** snapshots are built
- **THEN** `title` stored on the snapshot is Russian
- **AND** source headlines in `headlines` / `member_refs` MAY remain in
  the original language

#### Scenario: Already Russian title
- **WHEN** the best title is already predominantly Russian
- **THEN** the system SHALL NOT call an external translate for that title
