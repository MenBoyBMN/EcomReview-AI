"""Pytest session isolation and PostgreSQL 16 test database lifecycle."""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv(override=False)

# Isolate test collection from local production .env flags.
os.environ["ECOMREVIEW_ENV"] = "development"
os.environ["ECOMREVIEW_AGENT_LLM"] = "false"
os.environ["DEMO_CACHE_MODE"] = "true"

_DEFAULT_TEST_PG = "postgresql://ecom_user:ecom_password@127.0.0.1:5434/ecomreview_test"
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", _DEFAULT_TEST_PG).strip()
_RO_PASS = os.getenv("POSTGRES_RO_PASSWORD", "agent_readonly_pass").strip()
_BASE_TEST_HOST = (
    TEST_DATABASE_URL.split("@", 1)[1]
    if "@" in TEST_DATABASE_URL
    else "127.0.0.1:5434/ecomreview_test"
)
TEST_DATABASE_URL_RO = os.getenv(
    "TEST_DATABASE_URL_RO",
    f"postgresql://ecom_agent_ro:{_RO_PASS}@{_BASE_TEST_HOST}",
).strip()

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["DATABASE_URL_RO"] = TEST_DATABASE_URL_RO

_APP_TABLES: tuple[str, ...] = (
    "cskh_reply_templates",
    "offline_branches",
    "reply_delivery_logs",
    "website_bridge_configs",
    "fb_messenger_messages",
    "fb_messenger_threads",
    "user_shop_assignments",
    "marketing_assets",
    "notifications",
    "review_assignments",
    "usage_monthly",
    "tenant_subscriptions",
    "daily_aspect_metrics",
    "shop_marketplace_connections",
    "refresh_tokens",
    "audit_logs",
    "shop_api_keys",
    "alert_dispatches",
    "system_jobs_audit",
    "review_replies",
    "action_feedback",
    "actions",
    "insights",
    "opinions",
    "reviews",
    "pilot_shops",
    "users",
)


def _ensure_test_db_ready() -> None:
    db_name = TEST_DATABASE_URL.rsplit("/", 1)[-1].split("?", 1)[0]
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{db_name}"')

    init_sql_path = Path(__file__).resolve().parents[1] / "docker" / "db" / "init.sql"
    sql_content = init_sql_path.read_text(encoding="utf-8")
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_content)
        conn.commit()


@pytest.fixture(scope="session", autouse=True)
def _pg_session_lifecycle():
    _ensure_test_db_ready()
    yield
    from ecomreview.db.database import DatabaseManager

    DatabaseManager.close_pools()


@pytest.fixture(autouse=True)
def _clean_pg_tables(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DATABASE_URL_RO", TEST_DATABASE_URL_RO)
    from ecomreview.analyze.ai_resilience import reset_ai_resilience_state
    from ecomreview.api.rate_limit import (
        account_lockout,
        rate_limiter,
        tenant_job_quota,
        webhook_replay_guard,
    )

    reset_ai_resilience_state()
    rate_limiter.reset()
    account_lockout.reset()
    tenant_job_quota.reset()
    webhook_replay_guard.reset()
    r_client = rate_limiter._get_redis()
    if r_client is not None:
        try:
            for pattern in (
                "ecomreview:cb:*",
                "ecomreview:ai_sem:*",
                "ecomreview:ai_rpm:*",
                "ecomreview:absa:*",
            ):
                keys = list(r_client.scan_iter(pattern))
                if keys:
                    r_client.delete(*keys)
        except Exception:
            pass
    truncate_sql = f"TRUNCATE TABLE {', '.join(_APP_TABLES)} RESTART IDENTITY CASCADE"
    with psycopg.connect(TEST_DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(truncate_sql)
        conn.commit()
    yield


@pytest.fixture
def pg_db():
    from ecomreview.db.database import DatabaseManager

    return DatabaseManager(database_url=TEST_DATABASE_URL, database_url_ro=TEST_DATABASE_URL_RO)


# CreBy: MenBoyBMN
