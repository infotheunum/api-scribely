from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from common.active_topics import snapshot_newest_at


def test_snapshot_newest_at_from_member_refs() -> None:
    row = SimpleNamespace(
        member_refs=[
            {
                "published_at": "2026-12-04T10:00:00+00:00",
                "fetched_at": "2026-12-05T12:00:00Z",
            },
            {"published_at": "2026-12-05T08:00:00+00:00"},
        ]
    )
    newest = snapshot_newest_at(row)  # type: ignore[arg-type]
    assert newest == datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def test_snapshot_newest_at_empty() -> None:
    assert (
        snapshot_newest_at(SimpleNamespace(member_refs=[], built_at=None)) is None
    )  # type: ignore[arg-type]
    built = datetime(2026, 12, 5, 19, 0, tzinfo=UTC)
    assert (
        snapshot_newest_at(SimpleNamespace(member_refs=None, built_at=built)) == built
    )  # type: ignore[arg-type]
