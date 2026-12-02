## ADDED Requirements

### Requirement: Financial glossary confusion pairs SHALL be filterable

The rewrite review SHALL load AppSetting `rewrite.financial_glossary`
(merged with code defaults) and emit critical `glossary` findings when
the rewrite uses a confused term while the source uses the marked metric.

#### Scenario: Custody rebound as AUM is blocked

- **WHEN** the source text mentions assets under custody (or RU equivalent)
- **AND** the rewrite text uses AUM / assets under management for that figure
- **AND** the rewrite does not retain a custody marker
- **THEN** filters.glossary MUST include a critical finding

### Requirement: Hedge tokens near source numbers MUST survive rewrite

When a hedge phrase appears near a numeric token in the source, the rewrite
review SHALL flag the same number if the hedge is dropped.

#### Scenario: Preliminary figure becomes bare fact

- **WHEN** the source has a hedge such as «предварительно» within ±80 chars of a money/percent figure
- **AND** the rewrite repeats that figure without a hedge in the same window
- **THEN** filters.hedges MUST include a critical finding

### Requirement: Impersonal expert attribution SHALL be rejected

Anonymous expert/market-participant claims that are not present in the
source MUST produce a critical quote/attribution finding.

#### Scenario: Invented «эксперты считают»

- **WHEN** the rewrite contains «эксперты считают» (or EN «analysts say») outside quotes
- **AND** the source does not contain that impersonal construction
- **THEN** the quotes filter MUST report a critical finding with category `impersonal_attribution`
