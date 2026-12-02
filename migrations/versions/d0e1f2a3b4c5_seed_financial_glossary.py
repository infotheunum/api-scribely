"""seed rewrite.financial_glossary AppSetting

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
"""

from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None

_GLOSSARY = [
    {
        "label": "custody ≠ AUM",
        "source_markers": [
            "assets under custody",
            "under custody",
            "под кастоди",
            "кастодиальн",
            "assets in custody",
        ],
        "confused_as": [
            "assets under management",
            " under management",
            "aum",
            "под управлением",
            "активы под управлением",
        ],
    },
    {
        "label": "open interest ≠ оборот",
        "source_markers": [
            "open interest",
            "открытый интерес",
            "открытого интереса",
        ],
        "confused_as": [
            "trading volume",
            "объём торгов",
            "объем торгов",
            "оборот торгов",
            "торговый оборот",
        ],
    },
    {
        "label": "position notional ≠ realized loss",
        "source_markers": [
            "notional value",
            "notional size",
            "position size of",
            "размер позиции",
            "номинал позиции",
            "номинальная стоимость позиции",
        ],
        "confused_as": [
            "realized loss",
            "realized pnl",
            "убыток составил",
            "зафиксировал убыток",
            "зафиксировала убыток",
            "списал убыток",
            "списала убыток",
        ],
    },
    {
        "label": "blocked transactions ≠ attacks",
        "source_markers": [
            "blocked transaction",
            "blocked transactions",
            "заблокированн",
        ],
        "confused_as": [
            "number of attacks",
            "число атак",
            "количество атак",
            "атак было",
        ],
    },
]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text(
            """
            INSERT INTO app_setting (key, value, description)
            VALUES (
                'rewrite.financial_glossary',
                CAST(:value AS jsonb),
                'Confusion pairs for rewrite glossary filter '
                '(source_markers vs confused_as).'
            )
            ON CONFLICT (key) DO NOTHING
            """
        ),
        {"value": json.dumps(_GLOSSARY, ensure_ascii=False)},
    )


def downgrade() -> None:
    op.get_bind().execute(
        text("DELETE FROM app_setting WHERE key = 'rewrite.financial_glossary'")
    )
