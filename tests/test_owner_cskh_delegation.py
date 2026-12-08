"""Tests for Owner->CSKH review delegation, notifications, soft-locks, and replies."""

from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ecomreview.agent.reply_assistant import check_reply_guardrails, generate_customer_reply
from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter
from ecomreview.db.database import DatabaseManager


def _setup_delegation_app(tmp_path, monkeypatch):
    rate_limiter.reset()
    account_lockout.reset()
    monkeypatch.setenv("ECOMREVIEW_ENV", "production")
    monkeypatch.setenv("ECOMREVIEW_JWT_SECRET", "delegation-test-jwt-secret-key-at-least-32-chars")
    monkeypatch.setenv("ECOMREVIEW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ECOMREVIEW_CORS_ORIGINS", "https://pilot.ecomreview.vn")
    monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.delenv("ECOMREVIEW_API_KEY", raising=False)
    db = DatabaseManager()
    db.create_pilot_shop(slug="shop_a", name="Shop A")
    db.create_pilot_shop(slug="shop_b", name="Shop B")

    owner_a = db.upsert_user(
        email="owner@shopa.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Chủ Shop A",
        role="owner",
        allowed_shops=["shop_a"],
    )
    cskh_1 = db.upsert_user(
        email="cskh1@shopa.vn",
        password_hash=hash_password("Cskh1Pass123!"),
        full_name="Nguyễn Văn B",
        role="cskh",
        allowed_shops=["shop_a"],
    )
    cskh_2 = db.upsert_user(
        email="cskh2@shopa.vn",
        password_hash=hash_password("Cskh2Pass123!"),
        full_name="Trần Thị C",
        role="cskh",
        allowed_shops=["shop_a"],
    )
    cskh_other = db.upsert_user(
        email="cskh_b@shopb.vn",
        password_hash=hash_password("CskhBPass123!"),
        full_name="CSKH Shop B",
        role="cskh",
        allowed_shops=["shop_b"],
    )

    db.upsert_review_and_opinions(
        review_id="rev_smell",
        platform="shopee",
        shop="shop_a",
        product="ao_mua",
        rating=2,
        text_raw="Chất liệu chống thấm ổn nhưng mùi nhựa hơi nồng lúc mới mở túi",
        text_norm="chất liệu chống thấm ổn nhưng mùi nhựa hơi nồng lúc mới mở túi",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="negative",
        informative=True,
        variation="Xanh Than / XL",
        opinions=[
            {
                "aspect": "MATERIAL_DURABILITY",
                "polarity": "negative",
                "evidence": "mùi nhựa hơi nồng lúc mới mở túi",
            }
        ],
        created_at="2026-11-20",
    )
    db.upsert_review_and_opinions(
        review_id="rev_5_clean",
        platform="tiktok",
        shop="shop_a",
        product="ao_mua",
        rating=5,
        text_raw="Màu sắc đẹp thời trang, gấp gọn bỏ cốp xe tiện dụng đáng tiền",
        text_norm="màu sắc đẹp thời trang gấp gọn bỏ cốp xe tiện dụng đáng tiền",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="positive",
        informative=True,
        variation="Đỏ Đô / 2XL",
        opinions=[
            {"aspect": "ACCESSIBILITY_DESIGN", "polarity": "positive", "evidence": "màu sắc đẹp"}
        ],
        created_at="2026-11-24",
    )
    db.upsert_review_and_opinions(
        review_id="rev_5_hidden",
        platform="shopee",
        shop="shop_a",
        product="ao_mua",
        rating=5,
        text_raw="Giao nhanh nhưng bị thấm nước ở cổ áo",
        text_norm="giao nhanh nhưng bị thấm nước ở cổ áo",
        source="test",
        scenario_tag="shop_a",
        overall_sentiment="positive",
        informative=True,
        anomaly_flags=["HIDDEN_COMPLAINT"],
        opinions=[{"aspect": "WATERPROOF", "polarity": "negative", "evidence": "thấm nước"}],
        created_at="2026-11-25",
    )

    app = create_app()
    return app, db, owner_a, cskh_1, cskh_2, cskh_other


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def test_evidence_aware_reply_for_plastic_smell(tmp_path, monkeypatch):
    app, db, _o, _c1, _c2, _cb = _setup_delegation_app(tmp_path, monkeypatch)
    res = generate_customer_reply(
        review_id="rev_smell",
        scenario_tag="shop_a",
        mode="template",
        intent="guide_fix",
        db=db,
    )
    assert res["guardrail_report"]["passed"] is True
    assert "mùi nhựa" in res["reply_text"].lower()
    assert "thoáng mát" in res["reply_text"].lower()
    recheck = check_reply_guardrails(res["reply_text"], ["MATERIAL_DURABILITY"])
    assert recheck.passed


def test_owner_assign_cskh_soft_lock_reassign_and_notifications(tmp_path, monkeypatch):
    app, _db, _owner, cskh_1, cskh_2, cskh_other = _setup_delegation_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        owner_tok = _login(client, "owner@shopa.vn", "OwnerPass123!")
        c1_tok = _login(client, "cskh1@shopa.vn", "Cskh1Pass123!")
        c2_tok = _login(client, "cskh2@shopa.vn", "Cskh2Pass123!")

        # Workload list for shop_a shows only CSKH 1 & 2, blocks CSKH role
        assert (
            client.get(
                "/api/v1/team/cskh-workload?scenario_tag=shop_a",
                headers={"Authorization": f"Bearer {c1_tok}"},
            ).status_code
            == 403
        )
        wl = client.get(
            "/api/v1/team/cskh-workload?scenario_tag=shop_a",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert wl.status_code == 200
        assert {s["user_id"] for s in wl.json()["staff"]} == {cskh_1["id"], cskh_2["id"]}

        # CSKH cannot assign; Owner cannot assign to CSKH from another shop
        assert (
            client.post(
                "/api/v1/reviews/rev_smell/assign",
                json={"scenario_tag": "shop_a", "assigned_to_user_id": cskh_1["id"]},
                headers={"Authorization": f"Bearer {c1_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/reviews/rev_smell/assign",
                json={"scenario_tag": "shop_a", "assigned_to_user_id": cskh_other["id"]},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 400
        )

        # Owner assigns rev_smell to CSKH 1 with note & URGENT
        r_assign = client.post(
            "/api/v1/reviews/rev_smell/assign",
            json={
                "scenario_tag": "shop_a",
                "assigned_to_user_id": cskh_1["id"],
                "owner_note": "Hướng dẫn khách phơi thoáng trước khi đổi",
                "priority": "URGENT",
                "require_owner_approval": False,
            },
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_assign.status_code == 200
        assert r_assign.json()["assignment"]["assigned_to_user_id"] == cskh_1["id"]

        # CSKH 1 gets unread notification & sees it in assigned_to_me queue + full-text search
        notif_c1 = client.get(
            "/api/v1/notifications",
            headers={"Authorization": f"Bearer {c1_tok}"},
        ).json()
        assert notif_c1["unread_count"] == 1
        assert notif_c1["notifications"][0]["review_id"] == "rev_smell"

        q_mine = client.get(
            "/api/v1/reviews?scenario_tag=shop_a&queue=assigned_to_me",
            headers={"Authorization": f"Bearer {c1_tok}"},
        ).json()
        assert [r["review_id"] for r in q_mine["reviews"]] == ["rev_smell"]
        assert q_mine["queue_summary"]["assigned_to_me_count"] == 1

        q_text = client.get(
            "/api/v1/reviews?scenario_tag=shop_a&q=mùi nhựa",
            headers={"Authorization": f"Bearer {c1_tok}"},
        ).json()
        assert [r["review_id"] for r in q_text["reviews"]] == ["rev_smell"]

        # Soft-lock: CSKH 2 cannot draft or save case notes on rev_smell
        assert (
            client.post(
                "/api/v1/reviews/rev_smell/reply-draft?scenario_tag=shop_a&mode=template",
                headers={"Authorization": f"Bearer {c2_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                "/api/v1/reviews/rev_smell/case",
                json={"scenario_tag": "shop_a", "internal_note": "Tranh ca"},
                headers={"Authorization": f"Bearer {c2_tok}"},
            ).status_code
            == 403
        )

        # Owner reassigns to CSKH 2 -> CSKH 1 gets REVIEW_REASSIGNED, CSKH 2 gets REVIEW_ASSIGNED
        r_reassign = client.post(
            "/api/v1/reviews/rev_smell/assign",
            json={
                "scenario_tag": "shop_a",
                "assigned_to_user_id": cskh_2["id"],
                "owner_note": "Bận ca nên chuyển sang C xử lý",
                "priority": "URGENT",
            },
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_reassign.status_code == 200
        notif_c1_after = client.get(
            "/api/v1/notifications", headers={"Authorization": f"Bearer {c1_tok}"}
        ).json()
        assert any(n["event_type"] == "REVIEW_REASSIGNED" for n in notif_c1_after["notifications"])

        # CSKH 2 drafts, saves internal note, and sends -> Owner gets ASSIGNMENT_COMPLETED
        r_draft2 = client.post(
            "/api/v1/reviews/rev_smell/reply-draft?scenario_tag=shop_a&mode=template",
            headers={"Authorization": f"Bearer {c2_tok}"},
        )
        assert r_draft2.status_code == 200
        rep_id = r_draft2.json()["reply_id"]

        assert (
            client.patch(
                "/api/v1/reviews/rev_smell/case",
                json={
                    "scenario_tag": "shop_a",
                    "internal_note": "Đã nhắn khách phơi nơi thoáng mát",
                    "resolution_outcome": "Đã hướng dẫn khách sử dụng",
                },
                headers={"Authorization": f"Bearer {c2_tok}"},
            ).status_code
            == 200
        )
        r_sent = client.post(
            f"/api/v1/reviews/replies/{rep_id}/status",
            json={"status": "SENT"},
            headers={"Authorization": f"Bearer {c2_tok}"},
        )
        assert r_sent.status_code == 200
        notif_owner = client.get(
            "/api/v1/notifications", headers={"Authorization": f"Bearer {owner_tok}"}
        ).json()
        assert notif_owner["unread_count"] >= 1
        assert any(n["event_type"] == "ASSIGNMENT_COMPLETED" for n in notif_owner["notifications"])

        # Mark notifications read
        r_read = client.post(
            "/api/v1/notifications/read",
            json={},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_read.status_code == 200
        assert (
            client.get(
                "/api/v1/notifications", headers={"Authorization": f"Bearer {owner_tok}"}
            ).json()["unread_count"]
            == 0
        )


def test_require_owner_approval_needs_revision_and_safe_bulk_guards(tmp_path, monkeypatch):
    app, _db, _owner, cskh_1, _c2, _cb = _setup_delegation_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        owner_tok = _login(client, "owner@shopa.vn", "OwnerPass123!")
        c1_tok = _login(client, "cskh1@shopa.vn", "Cskh1Pass123!")

        # Assign with require_owner_approval=True
        assert (
            client.post(
                "/api/v1/reviews/rev_smell/assign",
                json={
                    "scenario_tag": "shop_a",
                    "assigned_to_user_id": cskh_1["id"],
                    "owner_note": "Ca nhạy cảm, trình duyệt trước khi gửi",
                    "require_owner_approval": True,
                },
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 200
        )

        # CSKH 1 drafts and tries direct SENT -> blocked 403
        d_res = client.post(
            "/api/v1/reviews/rev_smell/reply-draft?scenario_tag=shop_a&mode=template",
            headers={"Authorization": f"Bearer {c1_tok}"},
        )
        rep_id = d_res.json()["reply_id"]
        assert (
            client.post(
                f"/api/v1/reviews/replies/{rep_id}/status",
                json={"status": "SENT"},
                headers={"Authorization": f"Bearer {c1_tok}"},
            ).status_code
            == 403
        )

        # CSKH 1 submits PENDING_APPROVAL -> Owner returns with NEEDS_REVISION
        assert (
            client.post(
                f"/api/v1/reviews/replies/{rep_id}/status",
                json={"status": "PENDING_APPROVAL"},
                headers={"Authorization": f"Bearer {c1_tok}"},
            ).status_code
            == 200
        )
        r_rev = client.patch(
            "/api/v1/reviews/rev_smell/case",
            json={
                "scenario_tag": "shop_a",
                "status": "NEEDS_REVISION",
                "owner_feedback": "Nhắc thêm khách kiểm tra tem đổi trả trong 7 ngày.",
            },
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_rev.status_code == 200
        assert r_rev.json()["assignment"]["status"] == "NEEDS_REVISION"

        c1_notifs = client.get(
            "/api/v1/notifications", headers={"Authorization": f"Bearer {c1_tok}"}
        ).json()["notifications"]
        assert any(n["event_type"] == "REPLY_RETURNED" for n in c1_notifs)

        # CSKH 1 resubmits PENDING_APPROVAL -> Owner approves & sends
        assert (
            client.post(
                f"/api/v1/reviews/replies/{rep_id}/status",
                json={"status": "PENDING_APPROVAL"},
                headers={"Authorization": f"Bearer {c1_tok}"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/reviews/replies/{rep_id}/status",
                json={"status": "SENT"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 200
        )

        # safe_only=True blocks negative/hidden-complaint reviews in bulk-status
        r_bd = client.post(
            "/api/v1/reviews/bulk-reply-draft",
            json={"scenario_tag": "shop_a", "review_ids": ["rev_5_hidden", "rev_5_clean"]},
            headers={"Authorization": f"Bearer {c1_tok}"},
        )
        assert r_bd.status_code == 200
        draft_ids = [d["reply_id"] for d in r_bd.json()["drafts"]]
        r_bs = client.post(
            "/api/v1/reviews/replies/bulk-status",
            json={
                "scenario_tag": "shop_a",
                "reply_ids": draft_ids,
                "status": "SENT",
                "safe_only": True,
                "push_to_marketplace": False,
            },
            headers={"Authorization": f"Bearer {c1_tok}"},
        )
        assert r_bs.status_code == 200
        assert r_bs.json()["updated_count"] == 1
        assert r_bs.json()["rejected_count"] == 1

        # CSKH can trigger auto-reply 5 star
        r_auto = client.post(
            "/api/v1/reviews/auto-reply-5star",
            json={"scenario_tag": "shop_a", "push_to_marketplace": False},
            headers={"Authorization": f"Bearer {c1_tok}"},
        )
        assert r_auto.status_code == 200


# CreBy: MenBoyBMN
