"""Tests for System Admin Portal APIs (overview, users, passwords, tenants, jobs)."""

from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter
from ecomreview.db.database import DatabaseManager


def _setup_admin_test_app(tmp_path, monkeypatch):
    rate_limiter.reset()
    account_lockout.reset()
    monkeypatch.setenv("ECOMREVIEW_ENV", "production")
    monkeypatch.setenv("ECOMREVIEW_JWT_SECRET", "super-strong-admin-portal-jwt-secret-key-32b")
    monkeypatch.setenv("ECOMREVIEW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ECOMREVIEW_CORS_ORIGINS", "https://pilot.ecomreview.vn")
    monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.delenv("ECOMREVIEW_API_KEY", raising=False)
    db = DatabaseManager()
    db.create_pilot_shop(slug="shop_alpha", name="Shop Alpha")
    db.create_pilot_shop(slug="shop_beta", name="Shop Beta")

    admin_user = db.upsert_user(
        email="admin@ecom.vn",
        password_hash=hash_password("AdminPass123!"),
        full_name="Root Admin",
        role="admin",
        allowed_shops=["*"],
    )
    owner_user = db.upsert_user(
        email="owner@alpha.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner Alpha",
        role="owner",
        allowed_shops=["shop_alpha"],
    )
    cskh_user = db.upsert_user(
        email="cskh@alpha.vn",
        password_hash=hash_password("CskhPass123!"),
        full_name="CSKH Alpha",
        role="cskh",
        allowed_shops=["shop_alpha"],
    )

    db.upsert_review_and_opinions(
        review_id="alpha_r1",
        platform="shopee",
        shop="shop_alpha",
        product="ao_mua_1",
        rating=2,
        text_raw="Thấm nước nhẹ ở cổ áo",
        text_norm="thấm nước nhẹ ở cổ áo",
        source="test",
        scenario_tag="shop_alpha",
        overall_sentiment="negative",
        informative=True,
        opinions=[{"aspect": "WATERPROOF", "polarity": "negative", "evidence": "thấm nước"}],
        created_at="2026-10-15",
    )

    job_id = db.log_job_start("run_analysis", {"scenario_tag": "shop_alpha"})
    db.log_job_complete(
        job_id,
        status="failed",
        details={"scenario_tag": "shop_alpha", "error": "Timeout calling AI upstream"},
    )

    app = create_app()
    return app, db, admin_user, owner_user, cskh_user, job_id


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def test_admin_overview_and_rbac_enforcement(tmp_path, monkeypatch):
    app, _db, _admin, _owner, _cskh, _job_id = _setup_admin_test_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        admin_tok = _login(client, "admin@ecom.vn", "AdminPass123!")
        owner_tok = _login(client, "owner@alpha.vn", "OwnerPass123!")
        cskh_tok = _login(client, "cskh@alpha.vn", "CskhPass123!")

        r_admin = client.get(
            "/api/v1/admin/overview", headers={"Authorization": f"Bearer {admin_tok}"}
        )
        assert r_admin.status_code == 200, r_admin.text
        data = r_admin.json()
        assert data["summary"]["users"]["total"] == 3
        assert data["summary"]["users"]["by_role"]["admin"] == 1
        assert data["summary"]["shops"]["total"] == 2
        assert data["summary"]["jobs"]["failed"] == 1
        assert data["summary"]["total_reviews"] == 1
        assert len(data["tenants"]) == 2
        alpha_tenant = next(t for t in data["tenants"] if t["slug"] == "shop_alpha")
        assert alpha_tenant["review_count"] == 1
        assert alpha_tenant["assigned_users_count"] == 2

        for bad_tok in (owner_tok, cskh_tok):
            r_forb = client.get(
                "/api/v1/admin/overview", headers={"Authorization": f"Bearer {bad_tok}"}
            )
            assert r_forb.status_code == 403


def test_admin_update_user_revokes_old_token_and_last_admin_guard(tmp_path, monkeypatch):
    app, _db, admin_user, owner_user, _cskh, _job_id = _setup_admin_test_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        admin_tok = _login(client, "admin@ecom.vn", "AdminPass123!")
        owner_tok = _login(client, "owner@alpha.vn", "OwnerPass123!")

        # Cannot suspend or demote the last active admin
        r_lock_last = client.patch(
            f"/api/v1/users/{admin_user['id']}/status",
            json={"is_active": False},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_lock_last.status_code == 400

        r_demote_last = client.patch(
            f"/api/v1/users/{admin_user['id']}",
            json={"role": "owner", "allowed_shops": ["shop_alpha"]},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_demote_last.status_code == 400

        # Update owner_user: promote/edit shops to narrow or change role -> revokes old JWT
        r_upd = client.patch(
            f"/api/v1/users/{owner_user['id']}",
            json={
                "full_name": "Owner Updated",
                "role": "cskh",
                "allowed_shops": ["shop_beta"],
            },
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_upd.status_code == 200, r_upd.text
        body = r_upd.json()
        assert body["full_name"] == "Owner Updated"
        assert body["role"] == "cskh"
        assert body["allowed_shops"] == ["shop_beta"]

        # Old token must be rejected due to bumped token_version
        r_old_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {owner_tok}"})
        assert r_old_me.status_code == 401

        # Create second active admin -> now demoting/suspending another admin works
        r_new_admin = client.post(
            "/api/v1/users",
            json={
                "email": "admin2@ecom.vn",
                "password": "Admin2Pass123!",
                "full_name": "Second Admin",
                "role": "admin",
                "allowed_shops": ["*"],
            },
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_new_admin.status_code == 200, r_new_admin.text
        admin2_id = r_new_admin.json()["id"]

        r_demote_second = client.patch(
            f"/api/v1/users/{admin2_id}",
            json={"role": "owner", "allowed_shops": ["shop_alpha"]},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_demote_second.status_code == 200


def test_admin_reset_password_revokes_tokens_and_allows_new_login(tmp_path, monkeypatch):
    app, _db, _admin, owner_user, _cskh, _job_id = _setup_admin_test_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        admin_tok = _login(client, "admin@ecom.vn", "AdminPass123!")
        owner_tok = _login(client, "owner@alpha.vn", "OwnerPass123!")

        r_reset = client.post(
            f"/api/v1/users/{owner_user['id']}/reset-password",
            json={"new_password": "NewOwnerPass456!"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_reset.status_code == 200, r_reset.text

        # Old token must fail immediately
        r_old = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {owner_tok}"})
        assert r_old.status_code == 401

        # Old password fails, new password succeeds
        r_bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@alpha.vn", "password": "OwnerPass123!"},
        )
        assert r_bad_login.status_code == 401

        new_tok = _login(client, "owner@alpha.vn", "NewOwnerPass456!")
        assert new_tok


def test_admin_shop_status_jobs_dismiss_and_audit_filters(tmp_path, monkeypatch):
    app, _db, _admin, _owner, _cskh, job_id = _setup_admin_test_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        admin_tok = _login(client, "admin@ecom.vn", "AdminPass123!")
        owner_tok = _login(client, "owner@alpha.vn", "OwnerPass123!")

        # Owner cannot toggle shop status or dismiss jobs
        assert (
            client.patch(
                "/api/v1/shops/shop_alpha/status",
                json={"is_active": False},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/admin/jobs", headers={"Authorization": f"Bearer {owner_tok}"}
            ).status_code
            == 403
        )

        # Admin suspends shop_beta -> still visible in /api/v1/admin/overview with is_active=False
        r_susp = client.patch(
            "/api/v1/shops/shop_beta/status",
            json={"is_active": False},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_susp.status_code == 200, r_susp.text
        assert r_susp.json()["is_active"] is False

        ov = client.get(
            "/api/v1/admin/overview", headers={"Authorization": f"Bearer {admin_tok}"}
        ).json()
        assert ov["summary"]["shops"]["active"] == 1
        assert ov["summary"]["shops"]["inactive"] == 1
        beta_row = next(t for t in ov["tenants"] if t["slug"] == "shop_beta")
        assert beta_row["is_active"] is False

        # Re-activate shop_beta
        r_act = client.patch(
            "/api/v1/shops/shop_beta/status",
            json={"is_active": True},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_act.status_code == 200
        assert r_act.json()["is_active"] is True

        # List failed jobs and dismiss
        r_jobs = client.get(
            "/api/v1/admin/jobs?status=failed",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_jobs.status_code == 200
        assert r_jobs.json()["count"] == 1
        assert r_jobs.json()["jobs"][0]["id"] == job_id

        r_dismiss = client.post(
            f"/api/v1/admin/jobs/{job_id}/dismiss",
            json={"note": "Verified transient network failure"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_dismiss.status_code == 200, r_dismiss.text
        assert r_dismiss.json()["status"] == "dismissed"

        # Audit log filters by actor_role and search
        r_audit = client.get(
            "/api/v1/audit-logs?actor_role=admin&search=shop.status_update",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_audit.status_code == 200
        logs = r_audit.json()["logs"]
        assert len(logs) == 2
        assert all(log["action"] == "shop.status_update" for log in logs)


# CreBy: MenBoyBMN
