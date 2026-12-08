"""0008 add per-engine (Gemini / Ollama) monthly review counters to usage_monthly.

Revision ID: 0008_per_engine_usage_counters
Revises: 0007_subscriptions_and_usage
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0008_per_engine_usage_counters"
down_revision = "0007_subscriptions_and_usage"
branch_labels = None
depends_on = None

_COLUMNS = ("gemini_reviews_used", "ollama_reviews_used")


def _existing_columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns("usage_monthly")}


def upgrade() -> None:
    existing = _existing_columns()
    for col in _COLUMNS:
        if col not in existing:
            op.execute(f"ALTER TABLE usage_monthly ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    existing = _existing_columns()
    for col in _COLUMNS:
        if col in existing:
            op.execute(f"ALTER TABLE usage_monthly DROP COLUMN {col}")


# CreBy: MenBoyBMN
