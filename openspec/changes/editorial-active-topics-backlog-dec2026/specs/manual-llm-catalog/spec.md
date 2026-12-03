# manual-llm-catalog (delta)

## ADDED Requirements

### Requirement: GPT-4o mini is not offered for manual theme rewrite
The manual LLM catalog MUST NOT include `gpt-4o-mini` as a selectable
model. The default model MUST be `gpt-4.1-mini` unless a later change
documents otherwise.

#### Scenario: Catalog payload
- **WHEN** the client fetches the manual models catalog
- **THEN** no item has `id=gpt-4o-mini`
- **AND** `default_model` is `gpt-4.1-mini`

#### Scenario: Legacy client sends gpt-4o-mini
- **WHEN** enqueue receives `llm_model=gpt-4o-mini`
- **THEN** the server maps it to the current default model
- **AND** does not fail with 422 solely for this legacy id
