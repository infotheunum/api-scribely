from __future__ import annotations

from common.sponsor_markers import (
    find_sponsor_marker,
    find_sponsor_marker_in_html,
    with_sponsor_compliance_prefix,
)


def test_text_marker_and_compliance_prefix():
    assert find_sponsor_marker("Sponsored Content about a launch") == "Sponsored Content"
    assert find_sponsor_marker("This is Sponsored coverage of a launch") is None
    assert find_sponsor_marker("обычный текст без меток") is None
    # Editorial "in partnership with" is not a page sponsorship badge.
    assert (
        find_sponsor_marker("Nvidia worked in partnership with labs on the Senate briefing.")
        is None
    )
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


def test_html_ignores_al_jazeera_nav_sponsored_hub():
    # Every AJ article carries a site-wide menu link to /sponsored/ —
    # that must not quarantine climate/politics news as advertorial.
    chrome = (
        '<nav><ul><li class="menu__item menu__item--aje" '
        'data-testid="sub-menu-item">'
        '<a href="/sponsored/"><span>Sponsored Content</span></a></li>'
        '<li class="menu__item"><a href="/sponsored">'
        "<span>Paid Partner Content</span></a></li></ul></nav>"
        "<article><h1>Canada’s bill clears House of Commons</h1>"
        "<p>Prime Minister and Bill C-39 vote in the Senate.</p></article>"
    )
    assert find_sponsor_marker_in_html(chrome) is None


def test_html_still_flags_in_article_sponsored_badge():
    page = (
        '<nav><a href="/sponsored/"><span>Sponsored Content</span></a></nav>'
        "<article>"
        '<span class="sponsor-label">Sponsored</span>'
        "<p>Brand pitch body.</p>"
        "</article>"
    )
    assert find_sponsor_marker_in_html(page) == "Sponsored"


def test_html_ignores_sponsored_post_in_script_enums():
    html = (
        "<script>const e=["
        '"Landing Page","Sponsored Post","404 Page"];</script>'
        "<article><p>Ordinary news body without a badge.</p></article>"
    )
    assert find_sponsor_marker_in_html(html) is None


def test_html_ignores_techcrunch_mega_menu_partner_content():
    # Every TC article has mega-menu «Partner Content» → /sponsored/.
    # Pillowfort / Labs product news must not quarantine as advertorial.
    chrome = (
        '<p class="wp-block-techcrunch-mega-menu-link">'
        '\t<a href="/sponsored/" >\t\tPartner Content\t</a> </p>'
        '<p class="wp-block-techcrunch-mega-menu-link">'
        '\t<a href="/brand-studio/" >\t\tBrand Studio\t</a> </p>'
        "<article><h1>Google launches Pillowfort</h1>"
        "<p>Google Labs released a browser-based AI canvas for games.</p></article>"
    )
    assert find_sponsor_marker_in_html(chrome) is None
