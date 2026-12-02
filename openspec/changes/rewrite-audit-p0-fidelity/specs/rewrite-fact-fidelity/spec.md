## ADDED Requirements

### Requirement: Critical fact filters SHALL block rewrite acceptance by default

The rewrite orchestrator SHALL treat deterministic filter findings with
severity `critical` (missing / invented / distorted / quotes as marked
critical) as a hard failure when AppSetting
`quality_gate.critical_facts_block` is true (default), even if
`quality_gate.enabled` is false.

#### Scenario: Invented date rejected without full quality gate

- **WHEN** a rewrite draft contains a year not present in the source cluster
  and `fact_diff` marks it critical
- **AND** `quality_gate.critical_facts_block` is true
- **AND** `quality_gate.enabled` is false
- **THEN** the orchestrator MUST reject the attempt and regenerate (or
  exhaust attempts) instead of returning the draft as accepted

### Requirement: Sparse and incomplete sources MUST NOT force padded volume

For source text shorter than the sparse threshold, or when incomplete-source
heuristics match, the body length profile MUST use a reduced hard minimum and
target band so the model is not forced to invent prose to reach 1500–2500
characters.

#### Scenario: Truncated RSS uses sparse length profile

- **WHEN** cluster source text is under 800 characters or matches incomplete
  markers (e.g. "read the full story")
- **THEN** the rewrite hard-min MUST be the sparse floor (900)
- **AND** the prompt target band MUST stay within the sparse band
- **AND** `review_report.source_incomplete` MUST be true when markers or
  short length apply

### Requirement: Prompt v29 DRAFT SHALL encode audit fidelity rules

Creating prompt v29 from active MUST append an appendix that forbids invented
causality, anonymous "experts", stripping preliminary hedges, and rebinding
numbers to the wrong metric definition.

#### Scenario: v29 candidate is append-only draft

- **WHEN** an operator calls `create_v29_from_active`
- **THEN** a DRAFT PromptVersion is created (or returned if notes match)
- **AND** the previous ACTIVE version remains ACTIVE
