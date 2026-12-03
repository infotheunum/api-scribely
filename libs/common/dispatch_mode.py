"""dispatch.mode mutex — auto rewrite XOR manual (Актуальная тема)."""

from __future__ import annotations

from db.app_settings import get_setting, set_setting
from db.enums import DispatchMode
from sqlalchemy.orm import Session

MODE_SETTING_KEY = "dispatch.mode"


def get_dispatch_mode(db: Session) -> DispatchMode:
    raw = str(get_setting(db, MODE_SETTING_KEY, DispatchMode.AUTO.value) or "").strip().lower()
    if raw == DispatchMode.MANUAL.value:
        return DispatchMode.MANUAL
    return DispatchMode.AUTO


def set_dispatch_mode(db: Session, mode: DispatchMode | str) -> DispatchMode:
    value = DispatchMode(str(mode).strip().lower())
    set_setting(
        db,
        MODE_SETTING_KEY,
        value.value,
        description="Rewrite mutex: auto | manual",
        updated_by=None,
    )
    return value


def is_auto_dispatch(db: Session) -> bool:
    return get_dispatch_mode(db) == DispatchMode.AUTO


def is_manual_dispatch(db: Session) -> bool:
    return get_dispatch_mode(db) == DispatchMode.MANUAL
