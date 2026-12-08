"""0011 single shop_type per shop, owner_id, and channel-specific tables (PostgreSQL).

Revision ID: 0011_single_shop_type_and_channel_tables
Revises: 0010_multichannel_assets_and_public_form
Create Date: 2026-12-07
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0011_single_shop_type_and_channel_tables"
down_revision = "0010_multichannel_assets_and_public_form"
branch_labels = None
depends_on = None


def _existing_columns(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(table_name)}


def _existing_tables() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return set(inspector.get_table_names())


def upgrade() -> None:
    tables = _existing_tables()

    if "pilot_shops" in tables:
        shop_cols = _existing_columns("pilot_shops")
        if "shop_type" not in shop_cols:
            op.execute(
                "ALTER TABLE pilot_shops ADD COLUMN shop_type TEXT NOT NULL DEFAULT 'shopee'"
            )
        if "owner_id" not in shop_cols:
            op.execute(
                "ALTER TABLE pilot_shops ADD COLUMN owner_id "
                "INTEGER REFERENCES users(id) ON DELETE SET NULL"
            )
        if "settings_json" not in shop_cols:
            op.execute(
                "ALTER TABLE pilot_shops ADD COLUMN settings_json TEXT NOT NULL DEFAULT '{}'"
            )
        op.execute("CREATE INDEX IF NOT EXISTS idx_pilot_shops_owner ON pilot_shops(owner_id)")
        op.execute("CREATE INDEX IF NOT EXISTS idx_pilot_shops_type ON pilot_shops(shop_type)")

    if "reviews" in tables:
        rev_cols = _existing_columns("reviews")
        if "intent_type" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN intent_type TEXT NOT NULL DEFAULT 'review'")
        if "source_post_id" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN source_post_id TEXT")
        if "branch_name" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN branch_name TEXT")
        if "customer_contact" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN customer_contact TEXT")
        if "is_hidden" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN is_hidden INTEGER NOT NULL DEFAULT 0")
        if "external_author_id" not in rev_cols:
            op.execute("ALTER TABLE reviews ADD COLUMN external_author_id TEXT")
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_reviews_scenario_intent "
            "ON reviews(scenario_tag, intent_type)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_reviews_scenario_branch "
            "ON reviews(scenario_tag, branch_name)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_reviews_scenario_post "
            "ON reviews(scenario_tag, source_post_id)"
        )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS user_shop_assignments (
            user_id              INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            shop_slug            TEXT NOT NULL REFERENCES pilot_shops(slug) ON DELETE CASCADE,
            assigned_by_owner_id INTEGER,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, shop_slug)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS fb_messenger_threads (
            id                  SERIAL PRIMARY KEY,
            scenario_tag        TEXT NOT NULL,
            thread_id           TEXT NOT NULL,
            psid                TEXT NOT NULL,
            customer_name       TEXT NOT NULL DEFAULT '',
            last_message_text   TEXT NOT NULL DEFAULT '',
            last_message_at     TIMESTAMPTZ,
            intent_tag          TEXT NOT NULL DEFAULT 'lead',
            status              TEXT NOT NULL DEFAULT 'OPEN',
            assigned_to_user_id INTEGER,
            unread_count        INTEGER NOT NULL DEFAULT 0,
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (scenario_tag, thread_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_fb_threads_scenario_updated "
        "ON fb_messenger_threads(scenario_tag, updated_at DESC)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS fb_messenger_messages (
            id           SERIAL PRIMARY KEY,
            scenario_tag TEXT NOT NULL,
            thread_id    TEXT NOT NULL,
            mid          TEXT NOT NULL,
            sender_type  TEXT NOT NULL,
            message_text TEXT NOT NULL,
            sent_by      TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (scenario_tag, mid)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_fb_messages_thread "
        "ON fb_messenger_messages(scenario_tag, thread_id, id)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS website_bridge_configs (
            scenario_tag TEXT PRIMARY KEY REFERENCES pilot_shops(slug) ON DELETE CASCADE,
            pull_url                 TEXT NOT NULL DEFAULT '',
            pull_headers_enc         TEXT NOT NULL DEFAULT '',
            pull_field_map           TEXT NOT NULL DEFAULT '{}',
            reply_webhook_url        TEXT NOT NULL DEFAULT '',
            reply_webhook_secret_enc TEXT NOT NULL DEFAULT '',
            auto_push_reply          INTEGER NOT NULL DEFAULT 1,
            last_pull_at             TIMESTAMPTZ,
            last_pull_status         TEXT NOT NULL DEFAULT 'NEVER',
            updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS reply_delivery_logs (
            id               SERIAL PRIMARY KEY,
            scenario_tag     TEXT NOT NULL,
            reply_id         INTEGER REFERENCES review_replies(id) ON DELETE CASCADE,
            review_id        TEXT NOT NULL,
            target_url       TEXT NOT NULL,
            http_status      INTEGER,
            status           TEXT NOT NULL DEFAULT 'PENDING',
            attempt_count    INTEGER NOT NULL DEFAULT 1,
            error_message    TEXT NOT NULL DEFAULT '',
            response_snippet TEXT NOT NULL DEFAULT '',
            created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_reply_delivery_scenario "
        "ON reply_delivery_logs(scenario_tag, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS offline_branches (
            id           SERIAL PRIMARY KEY,
            scenario_tag TEXT NOT NULL REFERENCES pilot_shops(slug) ON DELETE CASCADE,
            branch_code  TEXT NOT NULL,
            name         TEXT NOT NULL,
            address      TEXT NOT NULL DEFAULT '',
            qr_token     TEXT NOT NULL UNIQUE,
            is_active    INTEGER NOT NULL DEFAULT 1,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (scenario_tag, branch_code)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_offline_branches_scenario "
        "ON offline_branches(scenario_tag, is_active)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS cskh_reply_templates (
            id           SERIAL PRIMARY KEY,
            scenario_tag TEXT NOT NULL REFERENCES pilot_shops(slug) ON DELETE CASCADE,
            title        TEXT NOT NULL,
            category     TEXT NOT NULL DEFAULT 'general',
            content      TEXT NOT NULL,
            created_by   TEXT,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_reply_templates_scenario "
        "ON cskh_reply_templates(scenario_tag, category)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cskh_reply_templates")
    op.execute("DROP TABLE IF EXISTS offline_branches")
    op.execute("DROP TABLE IF EXISTS reply_delivery_logs")
    op.execute("DROP TABLE IF EXISTS website_bridge_configs")
    op.execute("DROP TABLE IF EXISTS fb_messenger_messages")
    op.execute("DROP TABLE IF EXISTS fb_messenger_threads")
    op.execute("DROP TABLE IF EXISTS user_shop_assignments")


# CreBy: MenBoyBMN
