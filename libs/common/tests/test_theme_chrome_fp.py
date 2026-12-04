"""Chrome Sponsored/Partner false-positive detection."""

from __future__ import annotations

from common.theme_chrome_fp import (
    is_chrome_sponsor_false_positive_error,
    is_sponsored_exclusion_error,
)


def test_detects_aj_and_tc_chrome_errors():
    assert is_chrome_sponsor_false_positive_error(
        "Al Jazeera помечено как «Sponsored», а содержание касается Bill C-39."
    )
    assert is_chrome_sponsor_false_positive_error("TechCrunch page is labeled: «Partner Content».")
    assert is_chrome_sponsor_false_positive_error(
        "The Al Jazeera source is marked 'Sponsored' indicating promotional content"
    )
    assert is_chrome_sponsor_false_positive_error(
        "sponsored/partner source marker «in partnership with»"
    )
    # Real article badges are exclusions (Queue dismiss), not chrome FP restore.
    assert not is_chrome_sponsor_false_positive_error("Sponsored")
    assert is_sponsored_exclusion_error("Sponsored")
    assert is_sponsored_exclusion_error(
        'Material is marked as "Sponsored" on the coingape.com source'
    )
    assert is_sponsored_exclusion_error("Source is marked as 'Sponsored'")
    assert is_sponsored_exclusion_error(
        "COMPLIANCE: sponsored_or_partner — «Sponsored»"
    )
    assert not is_chrome_sponsor_false_positive_error("body_ru too short")
    assert not is_chrome_sponsor_false_positive_error("theme_sources_too_thin:614<1000")
    assert not is_chrome_sponsor_false_positive_error(None)
    # AJ chrome is FP, not a real sponsored exclusion for Queue-hide path.
    assert not is_sponsored_exclusion_error(
        "Al Jazeera помечено как «Sponsored», а содержание касается Bill C-39."
    )


def test_requeue_recoverable_thin_and_grpc():
    from common.theme_chrome_fp import _GRPC_UNAVAILABLE, _INTEGRITY_RETRY, _THIN_ERROR

    assert _THIN_ERROR.match("theme_sources_too_thin:614<1000")
    assert int(_THIN_ERROR.match("theme_sources_too_thin:614<1000").group(1)) >= 500
    assert _GRPC_UNAVAILABLE.search(
        "grpc:StatusCode.UNAVAILABLE:failed to connect to all addresses"
    )
    assert _INTEGRITY_RETRY.search(
        "unexpected_error: IntegrityError: (psycopg.errors.UniqueViolation) "
        'duplicate key value violates unique constraint "uq_raw_item_source_external_id"'
    )
