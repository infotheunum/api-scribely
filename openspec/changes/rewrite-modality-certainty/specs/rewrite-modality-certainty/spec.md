# rewrite-modality-certainty

## ADDED Requirements

### Requirement: Soft agency language MUST NOT become obligation

When the source uses recommend/urge/advisory language and the rewrite uses
oblige/require/mandate language without retaining a soft verb, the hedges
filter SHALL emit a critical `modality_upgrade` finding.

#### Scenario: NSA recommend becomes oblige
- **WHEN** source contains «рекомендовало» and rewrite contains «обязало»
- **THEN** filters.hedges status is critical and category is modality_upgrade

### Requirement: Unnamed disclosure caveat MUST be retained

When the source states that companies or private-disclosure details were not
named, and the rewrite still discusses the disclosure/discoveries without that
caveat, the hedges filter SHALL emit a critical `caveat_drop` finding.

#### Scenario: Caveat dropped
- **WHEN** source says companies were not named and rewrite says «причиной стали открытия» without «не назвали»
- **THEN** category caveat_drop is present

### Requirement: Risk assumption MUST NOT become categorical threat

When the source frames RSA/ECC as a risk assumption and the rewrite states it
as the main/primary threat, the hedges filter SHALL emit critical
`assumption_as_fact`.

#### Scenario: Prince risk framing
- **WHEN** source has «исходить из риска» and rewrite has «главную угрозу представляют»
- **THEN** category assumption_as_fact is present
