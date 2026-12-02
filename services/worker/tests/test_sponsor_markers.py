from __future__ import annotations

from common.sponsor_markers import (
    find_sponsor_marker,
    find_sponsor_marker_in_html,
    with_sponsor_compliance_prefix,
)


def test_text_marker_and_compliance_prefix():
    assert find_sponsor_marker("This is Sponsored coverage of a launch") == "Sponsored"
    assert find_sponsor_marker("обычный текст без меток") is None
    prefixed = with_sponsor_compliance_prefix("Body here.", "Sponsored")
    assert find_sponsor_marker(prefixed)
    assert "[COMPLIANCE: sponsored_or_partner" in prefixed


def test_html_badge_not_ad_rel_sponsored():
    # Help Net Security: every page has rel=sponsored on ad banners.
    ad_only = (
        "<aside><a rel='nofollow sponsored noopener' href='/ad'>ad</a></aside>"
        "<article><p>Real news about a product launch.</p></article>"
    )
    assert find_sponsor_marker_in_html(ad_only) is None

    badge = (
        '<span class="super-content-mark" style="margin-left: 3px;">Sponsored</span>'
        "<article><p>Product pitch.</p></article>"
    )
    assert find_sponsor_marker_in_html(badge) == "Sponsored"
