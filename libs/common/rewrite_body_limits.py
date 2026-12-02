"""Shared rewrite body length limits (worker + rewrite services).

Hard gate is a floor only: models that emit under the effective hard-min are
regenerated. There is no hard upper reject — bodies longer than the soft
aspiration band are accepted (editor can trim). Prompt still aims at the
target band.

Sparse / truncated RSS sources use a lower floor so the model is not forced
to invent prose to hit BODY_MIN_CHARS (editorial audit Dec 2026).
"""

# Hard floor for normal sources: shorter bodies are regenerated.
BODY_MIN_CHARS = 1500

# Aspiration in prompts (models aim here; not a second hard gate).
# Kept below the old 2500–3000 band so the model is not forced into filler.
BODY_TARGET_MIN = 1800
BODY_TARGET_MAX = 2300

# Soft upper guidance in prompts only — over-length is NOT rejected.
BODY_SOFT_MAX_CHARS = 4000

# Back-compat alias (was a hard max; now soft). Prefer BODY_SOFT_MAX_CHARS.
BODY_MAX_CHARS = BODY_SOFT_MAX_CHARS

# Truncated RSS / headline-only: do not demand 1500–3000 of invented copy.
# Teasers (~1–2 sentences) must stay short — padding was the Dec 2026 water.
SPARSE_SOURCE_CHARS = 1000
SPARSE_BODY_MIN_CHARS = 500
SPARSE_TARGET_MIN = 500
SPARSE_TARGET_MAX = 900


def is_sparse_source(source_chars: int) -> bool:
    return max(0, int(source_chars)) < SPARSE_SOURCE_CHARS


def body_min_chars_for_source(source_chars: int) -> int:
    """Editorial hard-min: lower for sparse/truncated sources."""
    if is_sparse_source(source_chars):
        return SPARSE_BODY_MIN_CHARS
    return BODY_MIN_CHARS
