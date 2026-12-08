"""0009 add locked_reason and locked_by_owner_id for account/shop lock cascade.

Revision ID: 0009_lock_reason_and_cascade
Revises: 0008_per_engine_usage_counters
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0009_lock_reason_and_cascade"
down_revision = "0008_per_engine_usage_counters"
branch_labels = None
depends_on = None


def _existing_columns(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(table_name)}


def upgrade() -> None:
    user_cols = _existing_columns("users")
    if "locked_reason" not in user_cols:
        op.execute("ALTER TABLE users ADD COLUMN locked_reason TEXT")
    if "locked_by_owner_id" not in user_cols:
        op.execute("ALTER TABLE users ADD COLUMN locked_by_owner_id INTEGER")

    shop_cols = _existing_columns("pilot_shops")
    if "locked_reason" not in shop_cols:
        op.execute("ALTER TABLE pilot_shops ADD COLUMN locked_reason TEXT")


def downgrade() -> None:
    user_cols = _existing_columns("users")
    if "locked_by_owner_id" in user_cols:
        op.execute("ALTER TABLE users DROP COLUMN locked_by_owner_id")
    if "locked_reason" in user_cols:
        op.execute("ALTER TABLE users DROP COLUMN locked_reason")

    shop_cols = _existing_columns("pilot_shops")
    if "locked_reason" in shop_cols:
        op.execute("ALTER TABLE pilot_shops DROP COLUMN locked_reason")


# CreBy: MenBoyBMN
