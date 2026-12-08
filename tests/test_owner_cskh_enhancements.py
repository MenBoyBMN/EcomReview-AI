"""Tests for Owner & CSKH enhancements: RBAC hardening, queue filters, escalation, team."""

from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter
from ecomreview.db.database import DatabaseManager


def _setup_app(tmp_path, monkeypatch):
    rate_limiter.reset()
    account_lockout.reset()
    monkeypatch.setenv("ECOMREVIEW_ENV", "production")
    monkeypatch.setenv("ECOMREVIEW_JWT_SECRET", "super-strong-owner-cskh-jwt-secret-key-32chars")
    monkeypatch.setenv("ECOMREVIEW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ECOMREVIEW_CORS_ORIGINS", "https://pilot.ecomreview.vn")
    monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.delenv("ECOMREVIEW_API_KEY", raising=False)
    db = DatabaseManager()
    db.create_pilot_shop(slug="shop_a", name="Shop A")
    db.create_pilot_shop(slug="shop_b", name="Shop B")

    owner_a = db.upsert_user(
        email="owner_a@shop.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner A",
        role="owner",
        allowed_shops=["shop_a"],
    )
    cskh_a = db.upsert_user(
        email="cskh_a@shop.vn",
        password_hash=hash_password("CskhPass123!"),
        full_name="CSKH A",
        role="cskh",
        allowed_shops=["shop_a"],
    )
    cskh_b = db.upsert_user(
        email="cskh_b@shop.vn",
        password_hash=hash_password("CskhBPass123!"),
        full_name="CSKH B",
        role="cskh",
        allowed_shops=["shop_b"],
    )

    # Seed 3 reviews in shop_a with varied ratings and reply states
    db.upsert_review_and_opinions(
        review_id="r_low_overdue",
        platform="shopee",
        shop="shop_a",
        product="ao_mua",
        rating=1,
        text_raw="Thấm nước nặng ở đường may",
        text_norm="thấm nước nặng ở đường may",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="negative",
        informative=True,
        opinions=[{"aspect": "WATERPROOF", "polarity": "negative", "evidence": "thấm nước"}],
        created_at="2020-01-01",
    )
    db.upsert_review_and_opinions(
        review_id="r_mid_sent",
        platform="tiktok",
        shop="shop_a",
        product="ao_mua",
        rating=3,
        text_raw="Tạm ổn nhưng giao hơi lâu",
        text_norm="tạm ổn nhưng giao hơi lâu",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="neutral",
        informative=True,
        opinions=[
            {"aspect": "PACKAGING_SHIPPING", "polarity": "negative", "evidence": "giao hơi lâu"}
        ],
        created_at="2026-10-01",
    )
    db.upsert_review_and_opinions(
        review_id="r_five_unreplied",
        platform="shopee",
        shop="shop_a",
        product="ao_mua",
        rating=5,
        text_raw="Áo mưa đẹp dày dặn rất ưng",
        text_norm="áo mưa đẹp dày dặn rất ưng",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="positive",
        informative=True,
        opinions=[{"aspect": "MATERIAL_DURABILITY", "polarity": "positive", "evidence": "dày dặn"}],
        created_at="2026-10-02",
    )

    rep_sent_id = db.insert_review_reply(
        review_id="r_mid_sent",
        scenario_tag="shop_a",
        reply_text="Dạ shop cảm ơn bạn đã góp ý, shop sẽ rút kinh nghiệm khâu giao hàng ạ.",
        status="SENT",
        created_by="cskh_a@shop.vn",
    )
    db.update_review_reply_external_sync(rep_sent_id, "FAILED", "Shopee 503")

    act_id = db.insert_action(
        scenario_tag="shop_a",
        action_type="PRODUCT_FIX",
        is_marketing=False,
        title="Fix seam",
        what_to_do="Gia cố đường may",
        why_rationale="Tỷ lệ thấm cao",
        how_and_when="48h",
        success_metric="Giảm lỗi 50%",
        effort="LOW",
        impact="HIGH",
        priority_score=4.5,
        insight_ids=["1"],
        evidence_review_ids=["r_low_overdue", "r_mid_sent"],
    )
    app = create_app()
    return app, db, owner_a, cskh_a, cskh_b, act_id


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def test_cskh_blocked_from_management_endpoints_while_keeping_allowed_reads(tmp_path, monkeypatch):
    app, _db, _owner_a, _cskh_a, _cskh_b, act_id = _setup_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        cskh_tok = _login(client, "cskh_a@shop.vn", "CskhPass123!")
        owner_tok = _login(client, "owner_a@shop.vn", "OwnerPass123!")

        blocked_urls = [
            "/api/v1/stats/overview?scenario_tag=shop_a",
            "/api/v1/stats/sku-breakdown?scenario_tag=shop_a",
            "/api/v1/executive/summary",
            "/api/v1/actions?scenario_tag=shop_a",
            f"/api/v1/actions/{act_id}/impact",
            "/api/v1/reports/export?scenario_tag=shop_a&format=xlsx",
            "/api/v1/team/cskh-performance?scenario_tag=shop_a",
        ]
        for url in blocked_urls:
            assert (
                client.get(url, headers={"Authorization": f"Bearer {cskh_tok}"}).status_code == 403
            )
            assert (
                client.get(url, headers={"Authorization": f"Bearer {owner_tok}"}).status_code == 200
            )

        # CSKH still allowed on insights, alerts, reviews, system capacity
        for url in [
            "/api/v1/insights?scenario_tag=shop_a",
            "/api/v1/alerts?scenario_tag=shop_a",
            "/api/v1/reviews?scenario_tag=shop_a",
            "/api/v1/system/capacity?scenario_tag=shop_a",
        ]:
            assert (
                client.get(url, headers={"Authorization": f"Bearer {cskh_tok}"}).status_code == 200
            )


def test_cskh_work_queue_filters_and_escalation_approval_gate(tmp_path, monkeypatch):
    app, _db, _owner_a, _cskh_a, _cskh_b, _act_id = _setup_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        cskh_tok = _login(client, "cskh_a@shop.vn", "CskhPass123!")
        owner_tok = _login(client, "owner_a@shop.vn", "OwnerPass123!")

        r_all = client.get(
            "/api/v1/reviews?scenario_tag=shop_a",
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_all.status_code == 200
        qsum = r_all.json()["queue_summary"]
        assert qsum["total_reviews"] == 3
        assert qsum["unreplied_count"] == 2
        assert qsum["sent_count"] == 1
        assert qsum["push_failed_count"] == 1
        assert qsum["sla_overdue_count"] == 1

        # Filter by max_rating=2 and sla_overdue_only
        r_low = client.get(
            "/api/v1/reviews?scenario_tag=shop_a&max_rating=2&sla_overdue_only=true",
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_low.status_code == 200
        assert [r["review_id"] for r in r_low.json()["reviews"]] == ["r_low_overdue"]

        # Filter by PUSH_FAILED
        r_failed = client.get(
            "/api/v1/reviews?scenario_tag=shop_a&reply_status=PUSH_FAILED",
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_failed.status_code == 200
        assert [r["review_id"] for r in r_failed.json()["reviews"]] == ["r_mid_sent"]

        # Escalation flow: CSKH drafts -> escalates to PENDING_APPROVAL -> CSKH blocked from sending
        r_draft = client.post(
            "/api/v1/reviews/r_low_overdue/reply-draft?scenario_tag=shop_a&mode=template",
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_draft.status_code == 200
        rep_id = r_draft.json()["reply_id"]

        r_esc = client.post(
            f"/api/v1/reviews/replies/{rep_id}/status",
            json={"status": "PENDING_APPROVAL"},
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_esc.status_code == 200
        assert r_esc.json()["status"] == "PENDING_APPROVAL"

        # CSKH cannot approve/send an escalated reply
        r_cskh_send = client.post(
            f"/api/v1/reviews/replies/{rep_id}/status",
            json={"status": "SENT"},
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_cskh_send.status_code == 403

        # Bulk status by CSKH rejects PENDING_APPROVAL reply
        r_bulk = client.post(
            "/api/v1/reviews/replies/bulk-status",
            json={"scenario_tag": "shop_a", "reply_ids": [rep_id], "status": "SENT"},
            headers={"Authorization": f"Bearer {cskh_tok}"},
        )
        assert r_bulk.status_code == 200
        assert r_bulk.json()["updated_count"] == 0
        assert r_bulk.json()["rejected_count"] == 1

        # Owner approves & sends escalated reply
        r_owner_send = client.post(
            f"/api/v1/reviews/replies/{rep_id}/status",
            json={"status": "SENT"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_owner_send.status_code == 200
        assert r_owner_send.json()["status"] == "SENT"


def test_owner_team_lifecycle_reset_password_and_cskh_performance(tmp_path, monkeypatch):
    app, _db, owner_a, cskh_a, cskh_b, _act_id = _setup_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        owner_tok = _login(client, "owner_a@shop.vn", "OwnerPass123!")
        cskh_tok = _login(client, "cskh_a@shop.vn", "CskhPass123!")

        # Owner cannot edit or reset password for CSKH outside their shops
        assert (
            client.patch(
                f"/api/v1/team/users/{cskh_b['id']}",
                json={"full_name": "Hacked"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/team/users/{cskh_b['id']}/reset-password",
                json={"new_password": "NewPassword123!"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 403
        )

        # Owner cannot assign unauthorized shop_b to cskh_a
        assert (
            client.patch(
                f"/api/v1/team/users/{cskh_a['id']}",
                json={"allowed_shops": ["shop_a", "shop_b"]},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 403
        )

        # Owner updates cskh_a name within shop_a
        r_upd = client.patch(
            f"/api/v1/team/users/{cskh_a['id']}",
            json={"full_name": "CSKH Alpha Pro", "allowed_shops": ["shop_a"]},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["full_name"] == "CSKH Alpha Pro"

        # Owner resets cskh_a password -> old token invalidated immediately
        r_rst = client.post(
            f"/api/v1/team/users/{cskh_a['id']}/reset-password",
            json={"new_password": "CskhNewPass789!"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_rst.status_code == 200
        assert (
            client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {cskh_tok}"}
            ).status_code
            == 401
        )
        assert _login(client, "cskh_a@shop.vn", "CskhNewPass789!")

        # Owner views CSKH performance metrics
        r_perf = client.get(
            "/api/v1/team/cskh-performance?scenario_tag=shop_a",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_perf.status_code == 200
        staff = r_perf.json()["staff"]
        assert len(staff) == 1
        assert staff[0]["staff_email"] == "cskh_a@shop.vn"
        assert staff[0]["replies_sent"] == 1
        assert staff[0]["push_failed_count"] == 1


# CreBy: MenBoyBMN
