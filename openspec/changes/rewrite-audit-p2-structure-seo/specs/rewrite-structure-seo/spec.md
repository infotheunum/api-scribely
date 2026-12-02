## ADDED Requirements

### Requirement: RU money amounts SHALL use thin-space grouping

Russian public rewrite fields MUST normalize Western thousand separators
in money-like tokens to space-grouped form with comma decimals.

#### Scenario: Comma thousands become spaces

- **WHEN** RU body contains `$1,600` or `$8,379.67`
- **THEN** schema validation MUST yield `$1 600` / `$8 379,67`

### Requirement: Lead without digits SHALL warn when source has figures

#### Scenario: Source has money, lead has none

- **WHEN** source/facts contain a money/percent figure
- **AND** the first body paragraph has no digit
- **THEN** title_lead filter MUST include a warning

### Requirement: Monolithic body structure SHALL warn

#### Scenario: Single long paragraph

- **WHEN** rewrite body is one paragraph longer than 900 characters
- **THEN** structure filter MUST warn

### Requirement: SEO pack SHALL warn on empty OG and bad slug

#### Scenario: seo_title set, og_title empty

- **WHEN** seo_title is non-empty and og_title is empty
- **THEN** seo_review MUST add a warning to sync OG fields
