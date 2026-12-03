"""Set generation schedule: weekdays 08–17, weekends off (manual).

Revision ID: g1a2b3c4d5e6
Revises: f2a3b4c5d6e7
Create Date: 2026-12-03
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "g1a2b3c4d5e6"
down_revision = "f2a3b4c5d6e7"
branch_labels = None
depends_on = None

SCHEDULE_KEY = "pipeline.generation_schedule"
START_KEY = "pipeline.generation_start_hour"
END_KEY = "pipeline.generation_end_hour"
WORKING_DAYS_KEY = "pipeline.generation_working_days"
WEEKDAYS_ONLY_KEY = "pipeline.generation_weekdays_only"

SCHEDULE = {
    "0": {"enabled": True, "start": 8, "end": 17},
    "1": {"enabled": True, "start": 8, "end": 17},
    "2": {"enabled": True, "start": 8, "end": 17},
    "3": {"enabled": True, "start": 8, "end": 17},
    "4": {"enabled": True, "start": 8, "end": 17},
    "5": {"enabled": False, "start": 8, "end": 17},
    "6": {"enabled": False, "start": 8, "end": 17},
}


def _upsert(conn, key: str, value, description: str) -> None:
    conn.execute(
        sa.text(
            """
            INSERT INTO app_setting (key, value, description)
            VALUES (:key, CAST(:value AS jsonb), :description)
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value,
                description = COALESCE(EXCLUDED.description, app_setting.description)
            """
        ),
        {
            "key": key,
            "value": json.dumps(value),
            "description": description,
        },
    )


def upgrade() -> None:
    conn = op.get_bind()
    _upsert(
        conn,
        SCHEDULE_KEY,
        SCHEDULE,
        "Per-weekday generation windows; weekdays 08–17, weekends off (manual).",
    )
    _upsert(conn, START_KEY, 8, "Legacy flat start hour (synced with weekday schedule).")
    _upsert(conn, END_KEY, 17, "Legacy flat end hour (synced with weekday schedule).")
    _upsert(conn, WORKING_DAYS_KEY, [0, 1, 2, 3, 4], "Enabled weekdays Mon=0 … Fri=4.")
    _upsert(conn, WEEKDAYS_ONLY_KEY, True, "True when only Mon–Fri are enabled.")


def downgrade() -> None:
    # Do not restore previous live values; leave schedule as-is.
    pass
