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

# Near-miss slack for the hard floor: 1431 vs 1500 still passes validation
# after length-editor retries often fail by tens of chars and dead-letter the
# cluster. Prompt target band stays higher; this only avoids killing drafts
# that already cleared ~93% of the floor without inventing filler.
BODY_NEAR_MISS_CHARS = 100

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
# Theme multi-source cards: half of sparse band so short wires still clear.
THEME_MIN_SOURCE_CHARS = max(500, SPARSE_SOURCE_CHARS // 2)

# Below this (article body only, not title wrapper): refuse rewrite.
# Empty CoinDesk “live updates” RSS was hitting hard-min 500 → ~600 chars of water.
MIN_REWRITABLE_SOURCE_BODY_CHARS = 280


def is_sparse_source(source_chars: int) -> bool:
    return max(0, int(source_chars)) < SPARSE_SOURCE_CHARS


def is_unrewritable_source_body(body_chars: int) -> bool:
    """True for headline-only / empty RSS — do not call the rewriter."""
    return max(0, int(body_chars)) < MIN_REWRITABLE_SOURCE_BODY_CHARS


def body_min_chars_for_source(source_chars: int) -> int:
    """Editorial hard-min: lower for sparse/truncated sources.

    Never demand a rewrite longer than the usable source mass on sparse
    inputs — that was forcing meta-filler up to SPARSE_BODY_MIN_CHARS.
    """
    n = max(0, int(source_chars))
    if is_sparse_source(n):
        return max(200, min(SPARSE_BODY_MIN_CHARS, n))
    return BODY_MIN_CHARS
