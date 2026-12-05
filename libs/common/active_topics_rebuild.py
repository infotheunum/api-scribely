"""Background rebuild of active-topic snapshots + Unum notify."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from db.app_settings import get_setting, set_setting
from sqlalchemy.orm import Session

from common.active_topics import build_active_topic_snapshots, list_active_topics
from common.dispatch_mode import get_dispatch_mode
from common.theunum_active_topics_webhook import notify_active_topics_rebuilt

logger = logging.getLogger(__name__)

# Set by Admin/API «Обновить темы сейчас»; worker polls+clusters then rebuilds.
MANUAL_REFRESH_KEY = "dispatch.active_topics_manual_refresh_at"


def request_manual_active_topics_refresh(db: Session) -> str:
    """Mark a manual Trends refresh for the worker (poll → cluster → rebuild)."""
    stamp = datetime.now(UTC).isoformat()
    set_setting(
        db,
        MANUAL_REFRESH_KEY,
        stamp,
        description="UTC ISO — worker runs poll+cluster+rebuild then clears.",
    )
    return stamp


def consume_manual_active_topics_refresh(db: Session) -> bool:
    """True once if a manual refresh was requested; clears the flag."""
    raw = get_setting(db, MANUAL_REFRESH_KEY, None)
    if not raw:
        return False
    set_setting(db, MANUAL_REFRESH_KEY, None)
    return True


def run_active_topics_rebuild(db: Session) -> dict:
    """Build snapshot, commit, notify Unum. Caller owns session lifecycle if needed."""
    from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS
    from common.theme_chrome_fp import sweep_theme_queue_noise

    sweep_theme_queue_noise(db, min_source_chars=THEME_MIN_SOURCE_CHARS)
    rows = build_active_topic_snapshots(db)
    db.commit()
    built_at, window_hours, listed = list_active_topics(db)
    mode = get_dispatch_mode(db).value
    payload = {
        "built_at": built_at.isoformat() if built_at is not None else None,
        "window_hours": window_hours,
        "item_count": len(listed),
        "mode": mode,
        "built_rows": len(rows),
    }
    notify_active_topics_rebuilt(
        built_at=payload["built_at"],
        window_hours=window_hours,
        item_count=len(listed),
        mode=mode,
    )
    logger.info(
        "active_topics rebuild done items=%s built=%s",
        len(listed),
        len(rows),
    )
    return payload
