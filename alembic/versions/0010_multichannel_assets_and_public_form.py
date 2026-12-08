"""0010 add marketing_assets table and config_json on shop_marketplace_connections.

Revision ID: 0010_multichannel_assets_and_public_form
Revises: 0009_lock_reason_and_cascade
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0010_multichannel_assets_and_public_form"
down_revision = "0009_lock_reason_and_cascade"
branch_labels = None
depends_on = None


def _existing_columns(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(table_name)}


def _existing_tables() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return set(inspector.get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    tables = _existing_tables()

    if "marketing_assets" not in tables:
        if dialect == "postgresql":
            op.execute(
                """
                CREATE TABLE IF NOT EXISTS marketing_assets (
                    id           SERIAL PRIMARY KEY,
                    action_id    INTEGER NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
                    scenario_tag TEXT NOT NULL,
                    asset_type   TEXT NOT NULL,
                    channel      TEXT NOT NULL DEFAULT 'facebook',
                    title        TEXT NOT NULL,
                    content      TEXT NOT NULL,
                    evidence_ids TEXT NOT NULL DEFAULT '[]',
                    mode_used    TEXT NOT NULL DEFAULT 'template',
                    status       TEXT NOT NULL DEFAULT 'DRAFT',
                    created_by   TEXT,
                    created_at   TEXT
                )
                """
            )
        else:
            op.execute(
                """
                CREATE TABLE IF NOT EXISTS marketing_assets (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_id    INTEGER NOT NULL,
                    scenario_tag TEXT NOT NULL,
                    asset_type   TEXT NOT NULL,
                    channel      TEXT NOT NULL DEFAULT 'facebook',
                    title        TEXT NOT NULL,
                    content      TEXT NOT NULL,
                    evidence_ids TEXT NOT NULL DEFAULT '[]',
                    mode_used    TEXT NOT NULL DEFAULT 'template',
                    status       TEXT NOT NULL DEFAULT 'DRAFT',
                    created_by   TEXT,
                    created_at   TEXT,
                    FOREIGN KEY (action_id) REFERENCES actions(id) ON DELETE CASCADE
                )
                """
            )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_marketing_assets_action "
            "ON marketing_assets(action_id, scenario_tag)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_marketing_assets_scenario "
            "ON marketing_assets(scenario_tag, created_at)"
        )

    if "shop_marketplace_connections" in tables:
        conn_cols = _existing_columns("shop_marketplace_connections")
        if "config_json" not in conn_cols:
            op.execute(
                "ALTER TABLE shop_marketplace_connections "
                "ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}'"
            )


def downgrade() -> None:
    tables = _existing_tables()
    if "shop_marketplace_connections" in tables:
        conn_cols = _existing_columns("shop_marketplace_connections")
        if "config_json" in conn_cols:
            op.execute("ALTER TABLE shop_marketplace_connections DROP COLUMN config_json")
    if "marketing_assets" in tables:
        op.execute("DROP TABLE IF EXISTS marketing_assets")


# CreBy: MenBoyBMN
