"""Shared rewrite body length limits (worker + rewrite services).

Hard gate is a floor only: models that emit under the effective hard-min are
regenerated. There is no hard upper reject — bodies longer than the soft
aspiration band are accepted (editor can trim). Prompt still aims at the
target band.

Sparse / truncated RSS sources use a lower floor so the model is not forced
to invent prose to hit BODY_MIN_CHARS (editorial audit Dec 2026).
"""

# Hard floor for normal sources. Shorter bodies fail once (no length-editor
# regenerate loop) — editor retries or skips manually from the theme queue.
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
# Theme Queue: refuse when stored source bodies are thinner than a real article.
# RSS teasers of a few hundred chars are not enough to rewrite from — editors
# should not see failed Queue cards for empty/headline-only materials.
THEME_MIN_SOURCE_CHARS = 1000


def theme_member_source_chars(member_refs: list | None) -> int:
    """Sum of stored ``body_chars`` (or body length) across theme member refs."""
    total = 0
    for ref in member_refs or []:
        if not isinstance(ref, dict):
            continue
        if "body_chars" in ref and ref.get("body_chars") is not None:
            total += max(0, int(ref["body_chars"]))
            continue
        body = ref.get("body")
        if isinstance(body, str):
            total += len(body.strip())
    return total


def theme_sources_too_thin(member_refs: list | None, *, min_chars: int | None = None) -> bool:
    floor = THEME_MIN_SOURCE_CHARS if min_chars is None else max(1, int(min_chars))
    return theme_member_source_chars(member_refs) < floor

# Auto + theme + rewrite: same floor. Below this — quarantine / error, never LLM.
# Sparse 500–900 band stays only as a defensive profile if thin slips past the gate;
# production dispatch must not rewrite teasers into short “articles”.
MIN_REWRITABLE_SOURCE_BODY_CHARS = THEME_MIN_SOURCE_CHARS


def is_sparse_source(source_chars: int) -> bool:
    return max(0, int(source_chars)) < SPARSE_SOURCE_CHARS


def is_unrewritable_source_body(body_chars: int) -> bool:
    """True when source body is under the shared 1000-char floor — do not rewrite."""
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
