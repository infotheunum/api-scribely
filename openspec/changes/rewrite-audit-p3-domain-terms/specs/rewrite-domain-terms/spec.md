## ADDED Requirements

### Requirement: Inverted Post-quantum / Post-AI wording SHALL be flagged critical

When the source discusses post-quantum or post-AI threats, the rewrite MUST
NOT describe a future without AI or quantum computing.

#### Scenario: PQAI inverted in RU body

- **WHEN** source text contains `post-quantum`, `post-AI`, `pqai`, or
  `постквант`
- **AND** RU rewrite contains inverted patterns such as `будущее без` with
  AI/quantum or `без квантовых`
- **THEN** the `domain_terms` filter MUST emit a critical finding
  `pq_pai_inverted`

#### Scenario: Correct PQ wording is clean

- **WHEN** source mentions post-quantum threats
- **AND** rewrite says the network prepares for threats linked to AI and
  quantum computing
- **THEN** `domain_terms` MUST NOT flag `pq_pai_inverted`

### Requirement: Oversimplified hash-based signatures SHALL warn

#### Scenario: Hash signatures called merely safer hashing

- **WHEN** source mentions hash-based signatures
- **AND** rewrite says `более безопасн` near `хеш` without signature wording
- **THEN** `domain_terms` MUST warn with `hash_sig_oversimplified`

### Requirement: Prompt V32 DRAFT SHALL append domain-term rules

#### Scenario: Operator creates V32 from ACTIVE

- **WHEN** an operator calls `create_v32_from_active`
- **THEN** a DRAFT PromptVersion MUST be created with V32 appendix notes
- **AND** the previous ACTIVE version MUST remain ACTIVE

### Requirement: Editorial near-dup default threshold SHALL be 0.88

#### Scenario: Code default without AppSetting override

- **WHEN** `dispatch.editorial_near_dup_threshold` is unset
- **THEN** the gate MUST use threshold 0.88
