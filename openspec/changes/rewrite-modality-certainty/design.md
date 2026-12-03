# Design

## Approach

1. **Deterministic first** — catch modality/caveat failures without LLM cost;
   wire into existing `check_hedges` so summary/critical_count already block
   advisory regenerate paths.
2. **Prompt second** — COMPACT v47 reminds the model before generation;
   Admin activates DRAFT → ACTIVE (seed never auto-retires live prompt).

## Categories

| category | severity | signal |
|---|---|---|
| modality_upgrade | critical (warning if soft verb also kept) | source recommend/urge vs rewrite oblige/require |
| caveat_drop | critical | source unnamed/private caveat + rewrite still talks disclosure without caveat |
| assumption_as_fact | critical | source «исходить из риска» vs rewrite «главную угрозу представляют» |
| private_public_conflation | warning | unnamed disclosure + causal bridge to Anthropic/papers |

## Out of scope

- Full NLP modality parser; closed RU/EN verb lists only.
- Auto-activate prompt on deploy.
