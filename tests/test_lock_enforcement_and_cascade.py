"""Tests for account/shop lock screens, Owner->CSKH cascade lock, and Alembic 0009."""

from __future__ import annotations

import os
from pathlib import Path

from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from alembic import command
from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter
from ecomreview.db.database import DatabaseManager


def _setup_lock_test_app(tmp_path, monkeypatch):
    rate_limiter.reset()
    account_lockout.reset()
    monkeypatch.setenv("ECOMREVIEW_ENV", "production")
    monkeypatch.setenv("ECOMREVIEW_JWT_SECRET", "super-strong-lock-cascade-jwt-secret-key-32b")
    monkeypatch.setenv("ECOMREVIEW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ECOMREVIEW_CORS_ORIGINS", "https://pilot.ecomreview.vn")
    monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.delenv("ECOMREVIEW_API_KEY", raising=False)
    db = DatabaseManager()
    db.create_pilot_shop(slug="shop_alpha", name="Hồng Hoa Shop")
    db.create_pilot_shop(slug="shop_beta", name="Lumina Shop")
    db.create_pilot_shop(slug="shop_gamma", name="Gamma Shop")

    admin_user = db.upsert_user(
        email="admin@ecom.vn",
        password_hash=hash_password("AdminPass123!"),
        full_name="Root Admin",
        role="admin",
        allowed_shops=["*"],
    )
    owner_alpha = db.upsert_user(
        email="owner@alpha.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner Alpha",
        role="owner",
        allowed_shops=["shop_alpha"],
    )
    cskh_active = db.upsert_user(
        email="cskh1@alpha.vn",
        password_hash=hash_password("CskhPass123!"),
        full_name="CSKH Active",
        role="cskh",
        allowed_shops=["shop_alpha"],
    )
    cskh_prelocked = db.upsert_user(
        email="cskh2@alpha.vn",
        password_hash=hash_password("CskhPass123!"),
        full_name="CSKH Prelocked",
        role="cskh",
        allowed_shops=["shop_alpha"],
    )
    db.set_user_active(
        user_id=int(cskh_prelocked["id"]),
        is_active=False,
        locked_reason="Nghỉ việc",
        cascade_owner=False,
    )
    multi_owner = db.upsert_user(
        email="multi@ecom.vn",
        password_hash=hash_password("MultiPass123!"),
        full_name="Multi Shop Owner",
        role="owner",
        allowed_shops=["shop_beta", "shop_gamma"],
    )

    app = create_app()
    return (
        app,
        db,
        admin_user,
        owner_alpha,
        cskh_active,
        cskh_prelocked,
        multi_owner,
    )


def _login_client(app, email: str, password: str) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return client


class TestLockEnforcementAndCascade:
    def test_direct_account_lock_blocks_login_refresh_and_active_sessions_with_reason(
        self, tmp_path, monkeypatch
    ):
        app, _db, _admin, _owner, cskh_active, _cskh2, _multi = _setup_lock_test_app(
            tmp_path, monkeypatch
        )
        admin_client = _login_client(app, "admin@ecom.vn", "AdminPass123!")
        owner_client = _login_client(app, "owner@alpha.vn", "OwnerPass123!")
        cskh_client = _login_client(app, "cskh1@alpha.vn", "CskhPass123!")

        r_lock = admin_client.patch(
            f"/api/v1/users/{cskh_active['id']}/status",
            json={"is_active": False, "reason": "Vi phạm quy trình CSKH"},
        )
        assert r_lock.status_code == 200, r_lock.text
        assert r_lock.json()["is_active"] is False
        assert r_lock.json()["locked_reason"] == "Vi phạm quy trình CSKH"

        # Active CSKH session immediately receives ACCOUNT_LOCKED
        r_me = cskh_client.get("/api/v1/auth/me")
        assert r_me.status_code == 401
        assert r_me.headers.get("X-Account-Locked") == "1"
        assert r_me.json()["detail"]["code"] == "ACCOUNT_LOCKED"
        assert r_me.json()["detail"]["scope"] == "account"
        assert r_me.json()["detail"]["reason"] == "Vi phạm quy trình CSKH"

        # Refresh token is revoked too
        r_ref = cskh_client.post("/api/v1/auth/refresh", json={})
        assert r_ref.status_code == 401

        # Wrong password still gives generic 401 (no account enumeration leak)
        anon = TestClient(app, base_url="https://testserver")
        r_wrong = anon.post(
            "/api/v1/auth/login",
            json={"email": "cskh1@alpha.vn", "password": "WrongPassword!"},
        )
        assert r_wrong.status_code == 401
        assert r_wrong.headers.get("X-Account-Locked") is None

        # Correct password returns 403 ACCOUNT_LOCKED with admin reason
        r_login_locked = anon.post(
            "/api/v1/auth/login",
            json={"email": "cskh1@alpha.vn", "password": "CskhPass123!"},
        )
        assert r_login_locked.status_code == 403
        assert r_login_locked.headers.get("X-Account-Locked") == "1"
        assert r_login_locked.json()["detail"]["code"] == "ACCOUNT_LOCKED"
        assert r_login_locked.json()["detail"]["reason"] == "Vi phạm quy trình CSKH"

        # Owner session stays unaffected
        assert owner_client.get("/api/v1/auth/me").status_code == 200

    def test_owner_lock_cascades_to_active_cskh_and_auto_unlocks(self, tmp_path, monkeypatch):
        app, db, _admin, owner_alpha, cskh_active, cskh_prelocked, _multi = _setup_lock_test_app(
            tmp_path, monkeypatch
        )
        admin_client = _login_client(app, "admin@ecom.vn", "AdminPass123!")
        owner_client = _login_client(app, "owner@alpha.vn", "OwnerPass123!")
        cskh_client = _login_client(app, "cskh1@alpha.vn", "CskhPass123!")

        r_lock = admin_client.patch(
            f"/api/v1/users/{owner_alpha['id']}/status",
            json={"is_active": False, "reason": "Chưa thanh toán gia hạn"},
        )
        assert r_lock.status_code == 200, r_lock.text
        body = r_lock.json()
        assert body["is_active"] is False
        assert [c["id"] for c in body["cascaded_cskh"]] == [cskh_active["id"]]

        # Both Owner and active CSKH sessions immediately blocked with ACCOUNT_LOCKED
        r_owner_me = owner_client.get("/api/v1/auth/me")
        assert r_owner_me.status_code == 401
        assert r_owner_me.headers.get("X-Account-Locked") == "1"
        assert r_owner_me.json()["detail"]["scope"] == "account"

        r_cskh_me = cskh_client.get("/api/v1/auth/me")
        assert r_cskh_me.status_code == 401
        assert r_cskh_me.headers.get("X-Account-Locked") == "1"
        assert r_cskh_me.json()["detail"]["scope"] == "owner_cascade"
        assert r_cskh_me.json()["detail"]["locked_by_owner_email"] == "owner@alpha.vn"
        assert r_cskh_me.json()["detail"]["reason"] == "Chưa thanh toán gia hạn"

        # Login for cascaded CSKH also shows owner_cascade lock screen
        anon = TestClient(app, base_url="https://testserver")
        r_cskh_login = anon.post(
            "/api/v1/auth/login",
            json={"email": "cskh1@alpha.vn", "password": "CskhPass123!"},
        )
        assert r_cskh_login.status_code == 403
        assert r_cskh_login.json()["detail"]["scope"] == "owner_cascade"

        # Pre-locked CSKH keeps original independent lock state & reason
        prelocked_row = db.get_user_by_id(int(cskh_prelocked["id"]))
        assert prelocked_row is not None
        assert prelocked_row["is_active"] is False
        assert prelocked_row["locked_by_owner_id"] is None
        assert prelocked_row["locked_reason"] == "Nghỉ việc"

        # Cannot unlock cascaded CSKH individually while Owner is still locked
        r_early_unlock = admin_client.patch(
            f"/api/v1/users/{cskh_active['id']}/status",
            json={"is_active": True},
        )
        assert r_early_unlock.status_code == 400

        # Unlocking Owner automatically restores cascaded CSKH, but keeps pre-locked CSKH locked
        r_unlock = admin_client.patch(
            f"/api/v1/users/{owner_alpha['id']}/status",
            json={"is_active": True},
        )
        assert r_unlock.status_code == 200, r_unlock.text
        assert [c["id"] for c in r_unlock.json()["restored_cskh"]] == [cskh_active["id"]]

        assert (
            anon.post(
                "/api/v1/auth/login",
                json={"email": "owner@alpha.vn", "password": "OwnerPass123!"},
            ).status_code
            == 200
        )
        assert (
            anon.post(
                "/api/v1/auth/login",
                json={"email": "cskh1@alpha.vn", "password": "CskhPass123!"},
            ).status_code
            == 200
        )
        r_prelocked_login = anon.post(
            "/api/v1/auth/login",
            json={"email": "cskh2@alpha.vn", "password": "CskhPass123!"},
        )
        assert r_prelocked_login.status_code == 403
        assert r_prelocked_login.json()["detail"]["reason"] == "Nghỉ việc"

    def test_shop_suspension_single_vs_multi_shop(self, tmp_path, monkeypatch):
        app, _db, _admin, _owner, _cskh1, _cskh2, _multi = _setup_lock_test_app(
            tmp_path, monkeypatch
        )
        admin_client = _login_client(app, "admin@ecom.vn", "AdminPass123!")
        owner_client = _login_client(app, "owner@alpha.vn", "OwnerPass123!")
        cskh_client = _login_client(app, "cskh1@alpha.vn", "CskhPass123!")
        multi_client = _login_client(app, "multi@ecom.vn", "MultiPass123!")

        # Suspend shop_alpha with reason
        r_susp_alpha = admin_client.patch(
            "/api/v1/shops/shop_alpha/status",
            json={"is_active": False, "reason": "Tạm ngưng bảo trì"},
        )
        assert r_susp_alpha.status_code == 200, r_susp_alpha.text
        assert r_susp_alpha.json()["is_active"] is False
        assert r_susp_alpha.json()["locked_reason"] == "Tạm ngưng bảo trì"

        # Single-shop Owner and CSKH immediately get ACCOUNT_LOCKED (scope='shop')
        for client in (owner_client, cskh_client):
            r_me = client.get("/api/v1/auth/me")
            assert r_me.status_code == 401
            assert r_me.headers.get("X-Account-Locked") == "1"
            detail = r_me.json()["detail"]
            assert detail["code"] == "ACCOUNT_LOCKED"
            assert detail["scope"] == "shop"
            assert detail["reason"] == "Tạm ngưng bảo trì"
            assert detail["locked_shops"][0]["slug"] == "shop_alpha"

        anon = TestClient(app, base_url="https://testserver")
        r_login_shop_locked = anon.post(
            "/api/v1/auth/login",
            json={"email": "owner@alpha.vn", "password": "OwnerPass123!"},
        )
        assert r_login_shop_locked.status_code == 403
        assert r_login_shop_locked.json()["detail"]["scope"] == "shop"

        # Multi-shop Owner can still access active shop_gamma, but is blocked from shop_beta
        assert multi_client.get("/api/v1/auth/me").status_code == 200
        assert multi_client.get("/api/v1/stats/overview?scenario_tag=shop_gamma").status_code == 200

        # Suspend shop_beta -> multi-shop Owner still sees shop_gamma, blocked from shop_beta
        assert (
            admin_client.patch(
                "/api/v1/shops/shop_beta/status",
                json={"is_active": False, "reason": "Tạm khóa Beta"},
            ).status_code
            == 200
        )
        shops_res = multi_client.get("/api/v1/shops")
        assert shops_res.status_code == 200
        assert [s["slug"] for s in shops_res.json()["shops"]] == ["shop_gamma"]

        assert multi_client.get("/api/v1/stats/overview?scenario_tag=shop_gamma").status_code == 200
        r_blocked_shop = multi_client.get("/api/v1/stats/overview?scenario_tag=shop_beta")
        assert r_blocked_shop.status_code == 403
        assert r_blocked_shop.json()["detail"]["code"] == "SHOP_SUSPENDED"

        # Suspending the remaining shop_gamma locks multi-shop Owner completely
        r_susp_gamma = admin_client.patch(
            "/api/v1/shops/shop_gamma/status",
            json={"is_active": False, "reason": "Đóng toàn bộ gian hàng"},
        )
        assert r_susp_gamma.status_code == 200
        r_multi_me = multi_client.get("/api/v1/auth/me")
        assert r_multi_me.status_code == 401
        assert r_multi_me.headers.get("X-Account-Locked") == "1"
        assert r_multi_me.json()["detail"]["scope"] == "shop"

        # Re-activating shop_alpha restores single-shop Owner login immediately
        assert (
            admin_client.patch(
                "/api/v1/shops/shop_alpha/status",
                json={"is_active": True},
            ).status_code
            == 200
        )
        assert (
            anon.post(
                "/api/v1/auth/login",
                json={"email": "owner@alpha.vn", "password": "OwnerPass123!"},
            ).status_code
            == 200
        )

    def test_alembic_0009_lock_columns_migration(self):
        pg_url = os.environ["DATABASE_URL"]
        sa_url = pg_url.replace("postgresql://", "postgresql+psycopg://", 1)
        repo_root = Path(__file__).resolve().parents[1]
        cfg = Config(str(repo_root / "alembic.ini"))
        cfg.set_main_option("script_location", str(repo_root / "alembic"))
        cfg.set_main_option("sqlalchemy.url", sa_url)
        command.upgrade(cfg, "head")

        db = DatabaseManager()
        with db.get_connection(read_only=False) as conn:
            user_cols = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
                ).fetchall()
            }
            shop_cols = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'pilot_shops'"
                ).fetchall()
            }
        assert {"locked_reason", "locked_by_owner_id"}.issubset(user_cols)
        assert "locked_reason" in shop_cols


# CreBy: MenBoyBMN
