"""Tag slug normalization (rippleripple → ripple)."""

from rewrite_app.rewrite.schemas import TagCandidateSchema


def test_collapse_doubled_tag_slug():
    tag = TagCandidateSchema(slug="rippleripple", name="Ripple")
    assert tag.slug == "ripple"
    assert tag.name == "Ripple"


def test_keeps_normal_slug():
    tag = TagCandidateSchema(slug="crypto-market", name="Рынок криптовалют")
    assert tag.slug == "crypto-market"
