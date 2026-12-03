"""Unit tests for same-story fingerprint (Aikido-style dual cards)."""

from __future__ import annotations

from common.active_topics import member_claim_keys, stories_overlap


def test_aikido_funding_variants_overlap_by_title_tokens():
    # EN-only vs RU-only cards (no shared URL / cluster) — real Admin case.
    a = member_claim_keys(
        [
            {
                "cluster_id": "11111111-1111-1111-1111-111111111111",
                "raw_item_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "title": "Aikido Security raises $370 million at $4 billion valuation",
                "url": "https://techcrunch.com/2026/12/aikido-funding",
            }
        ],
        title="Aikido Security raises $370 million at $4 billion valuation",
    )
    b = member_claim_keys(
        [
            {
                "cluster_id": "22222222-2222-2222-2222-222222222222",
                "raw_item_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "title": "Aikido Security привлекла $370 млн при оценке в $4 млрд",
                "url": "https://tech.eu/2026/12/aikido-round",
            }
        ],
        title="Aikido Security привлекла $370 млн при оценке в $4 млрд",
    )
    assert stories_overlap(a, b)


def test_shared_url_counts_as_same_story():
    a = member_claim_keys(
        [
            {
                "cluster_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "url": "https://www.example.com/story/1?utm=x",
                "title": "Completely different headline one",
            }
        ]
    )
    b = member_claim_keys(
        [
            {
                "cluster_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "url": "https://example.com/story/1",
                "title": "Other headline entirely unrelated",
            }
        ]
    )
    assert stories_overlap(a, b)


def test_unrelated_topics_do_not_overlap():
    a = member_claim_keys(
        [
            {
                "cluster_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "title": "Bitcoin falls below 54000 dollars",
                "url": "https://coindesk.com/btc-drop",
            }
        ],
        title="Крипторынок скорректировался, биткоин упал ниже $54 000",
    )
    b = member_claim_keys(
        [
            {
                "cluster_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "title": "Howard Lutnick agrees to testify on Nvidia chip exports",
                "url": "https://reuters.com/lutnick-nvidia",
            }
        ],
        title="Говард Латник согласился дать показания по экспорту чипов Nvidia",
    )
    assert not stories_overlap(a, b)
