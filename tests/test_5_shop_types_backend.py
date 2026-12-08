"""Comprehensive Stage 3 tests for all 5 independent shop_types and CSKH capabilities."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
from fastapi.testclient import TestClient

from ecomreview.agent.reply_assistant import check_reply_guardrails
from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app


def _make_client_and_owner():
    app = create_app()
    client = TestClient(app)
    db = app.state.db
    db.upsert_user(
        email="owner@ecom.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner One",
        role="owner",
        allowed_shops=[],
    )
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    )
    assert login.status_code == 200
    tok = login.json()["access_token"]
    return client, db, {"Authorization": f"Bearer {tok}"}


def test_5_shop_types_registry_creation_and_hub_isolation():
    """Owner creates 5 independent shops (1 per shop_type) and receives hub summaries."""
    client, _db, hdrs = _make_client_and_owner()

    st_resp = client.get("/api/v1/shop-types", headers=hdrs)
    assert st_resp.status_code == 200
    codes = [item["code"] for item in st_resp.json()["shop_types"]]
    assert codes == ["shopee", "tiktok", "facebook", "website", "offline_store"]

    created_slugs = {}
    for st in codes:
        r = client.post(
            "/api/v1/workspace/shops",
            headers=hdrs,
            json={
                "name": f"Shop {st.upper()}",
                "shop_type": st,
                "industry": "raincoat",
                "initial_branch_name": "Chi nhánh Q1" if st == "offline_store" else None,
            },
        )
        assert r.status_code in (200, 201), r.text
        body = r.json()
        assert body["shop_type"] == st
        assert body["platforms"] == [st]
        created_slugs[st] = body["slug"]

    hub = client.get("/api/v1/shops", headers=hdrs)
    assert hub.status_code == 200
    shops_by_type = {s["shop_type"]: s for s in hub.json()["shops"]}
    assert set(shops_by_type.keys()) == set(codes)
    for s in shops_by_type.values():
        assert "hub_summary" in s

    # Refresh Owner JWT after creating 5 shops so allowed_shops includes them
    login2 = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    )
    hdrs2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}
    for st, slug in created_slugs.items():
        ca = client.get(f"/api/v1/shops/{slug}/channel-analytics", headers=hdrs2)
        assert ca.status_code == 200, ca.text
        assert ca.json()["shop_type"] == st
        ov = client.get(f"/api/v1/stats/overview?scenario_tag={slug}", headers=hdrs2)
        assert ov.status_code == 200, ov.text
        ov_body = ov.json()
        assert ov_body["shop_type"] == st
        assert ov_body["platform_counts"] == {st: 0}


def test_manual_entry_blocking_and_file_upload_platform_enforcement():
    """Shopee/TikTok/Website hard-block single manual entry; Facebook/Offline allow it."""
    client, db, hdrs = _make_client_and_owner()
    for idx, st in enumerate(["shopee", "tiktok", "website", "facebook", "offline_store"]):
        slug = f"shop_{st}_{idx}"
        db.create_pilot_shop(slug=slug, name=f"Shop {st}", shop_type=st, owner_id=1)
    # Refresh owner JWT with updated shop permissions
    db.upsert_user(
        email="owner@ecom.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner One",
        role="owner",
        allowed_shops=[
            "shop_shopee_0",
            "shop_tiktok_1",
            "shop_website_2",
            "shop_facebook_3",
            "shop_offline_store_4",
        ],
    )
    tok = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    ).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    for idx, st in enumerate(["shopee", "tiktok", "website"]):
        slug = f"shop_{st}_{idx}"
        res = client.post(
            "/api/v1/reviews/upload",
            headers=hdrs,
            json={
                "scenario_tag": slug,
                "analyzer_method": "b1_rule",
                "manual_entry": True,
                "reviews": [
                    {
                        "review_id": "m1",
                        "rating": 5,
                        "text": "Hàng đẹp lắm shop",
                        "source": "manual",
                    }
                ],
            },
        )
        assert res.status_code == 403

    for idx, st in [(3, "facebook"), (4, "offline_store")]:
        slug = f"shop_{st}_{idx}"
        res = client.post(
            "/api/v1/reviews/upload",
            headers=hdrs,
            json={
                "scenario_tag": slug,
                "analyzer_method": "b1_rule",
                "manual_entry": True,
                "reviews": [
                    {
                        "review_id": f"m_{st}",
                        "rating": 5,
                        "text": "Rất hài lòng",
                        "source": "manual",
                    }
                ],
            },
        )
        assert res.status_code == 200

    # File upload onto tiktok forces platform='tiktok' even if form passes shopee
    csv_data = "review_id,rating,text,variation\ntt_1,1,Áo sai mẫu live bị thấm nước,Đỏ-L\n"
    up = client.post(
        "/api/v1/reviews/upload-file",
        headers=hdrs,
        data={
            "scenario_tag": "shop_tiktok_1",
            "analyzer_method": "b1_rule",
            "platform": "shopee",
        },
        files={"file": ("tt.csv", csv_data.encode("utf-8"), "text/csv")},
    )
    assert up.status_code == 200, up.text
    assert up.json()["platform"] == "tiktok"
    ca = client.get("/api/v1/shops/shop_tiktok_1/channel-analytics", headers=hdrs).json()
    assert ca["live_video_mismatch_signals"]["count"] == 1
    assert ca["negative_review_rate"] == 100.0


def test_adaptive_g3_guardrails_marketplace_vs_owned_channels():
    """Links/phone blocked strictly on Shopee/TikTok, allowed on Facebook/Website/Offline."""
    txt = (
        "Dạ Shop đã ghi nhận phản hồi về chống thấm nước và mời Quý khách xem "
        "hướng dẫn bảo hành tại https://mybrand.vn/bao-hanh hoặc gọi 0901234567 ạ."
    )
    assert check_reply_guardrails(txt, ["WATERPROOF"], platform="shopee").passed is False
    assert check_reply_guardrails(txt, ["WATERPROOF"], platform="tiktok").passed is False
    assert check_reply_guardrails(txt, ["WATERPROOF"], platform="facebook").passed is True
    assert check_reply_guardrails(txt, ["WATERPROOF"], platform="website").passed is True
    assert check_reply_guardrails(txt, ["WATERPROOF"], platform="offline_store").passed is True


def test_facebook_webhook_insights_messenger_private_reply_and_hide(monkeypatch):
    """Full Facebook Page flow: webhook verify/HMAC, lead triage, post insights, Messenger, hide."""
    monkeypatch.setenv("FACEBOOK_WEBHOOK_VERIFY_TOKEN", "fb_verify_123")
    monkeypatch.setenv("FACEBOOK_APP_SECRET", "fb_app_sec_456")

    client, db, hdrs = _make_client_and_owner()
    db.create_pilot_shop(slug="fb_shop", name="FB Brand", shop_type="facebook", owner_id=1)
    db.upsert_marketplace_connection(
        scenario_tag="fb_shop",
        platform="facebook",
        external_shop_id="page_999",
        shop_name="FB Brand",
        access_token="dummy_token",
    )
    db.upsert_user(
        email="owner@ecom.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner One",
        role="owner",
        allowed_shops=["fb_shop"],
    )
    tok = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    ).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    # 1. Webhook GET verify handshake
    bad = client.get(
        "/api/v1/webhooks/facebook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=999"
    )
    assert bad.status_code == 403
    ok = client.get(
        "/api/v1/webhooks/facebook?hub.mode=subscribe&hub.verify_token=fb_verify_123&hub.challenge=CHAL42"
    )
    assert ok.status_code == 200
    assert ok.text == "CHAL42"

    # 2. Webhook POST with HMAC signature (comment Lead + Messenger msg)
    wh_payload = {
        "object": "page",
        "entry": [
            {
                "id": "page_999",
                "changes": [
                    {
                        "field": "feed",
                        "value": {
                            "comment_id": "c_101",
                            "post_id": "post_88",
                            "message": "Áo mưa này giá bao nhiêu shop ơi còn size XL không?",
                            "from": {"id": "user_55"},
                        },
                    }
                ],
                "messaging": [
                    {
                        "sender": {"id": "psid_777"},
                        "recipient": {"id": "page_999"},
                        "message": {"mid": "m_in_1", "text": "Tư vấn mình mẫu đi xe máy"},
                    }
                ],
            }
        ],
    }
    raw_bytes = json.dumps(wh_payload).encode("utf-8")
    sig = "sha256=" + hmac.new(b"fb_app_sec_456", raw_bytes, hashlib.sha256).hexdigest()

    bad_post = client.post(
        "/api/v1/webhooks/facebook",
        content=raw_bytes,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert bad_post.status_code == 403

    good_post = client.post(
        "/api/v1/webhooks/facebook",
        content=raw_bytes,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert good_post.status_code == 200, good_post.text
    assert good_post.json()["ingested_comments"] == 1
    assert good_post.json()["ingested_messages"] == 1

    # 3. Reviews filter by intent_type + Post Insights
    leads = client.get("/api/v1/reviews?scenario_tag=fb_shop&intent_type=lead", headers=hdrs).json()
    assert leads["count"] == 1
    assert leads["reviews"][0]["intent_type"] == "lead"

    pi = client.get("/api/v1/shops/fb_shop/facebook/post-insights", headers=hdrs).json()
    assert pi["posts"][0]["source_post_id"] == "post_88"
    assert pi["posts"][0]["lead_count"] == 1

    # 4. Messenger threads, messages, AI reply draft, reply, private reply & hide
    threads = client.get("/api/v1/shops/fb_shop/facebook/messenger/threads", headers=hdrs).json()
    assert len(threads["threads"]) == 1
    tid = threads["threads"][0]["thread_id"]

    draft = client.post(
        f"/api/v1/shops/fb_shop/facebook/messenger/threads/{tid}/reply-draft",
        headers=hdrs,
        json={"intent": "general"},
    ).json()
    assert draft["detected_intent"] == "lead"
    assert draft["guardrail_report"]["passed"] is True

    sent = client.post(
        f"/api/v1/shops/fb_shop/facebook/messenger/threads/{tid}/reply",
        headers=hdrs,
        json={"message_text": draft["reply_text"]},
    )
    assert sent.status_code == 200
    assert sent.json()["thread"]["unread_count"] == 0

    pr = client.post(
        "/api/v1/shops/fb_shop/facebook/comments/fb_c_101/private-reply",
        headers=hdrs,
        json={"message_text": "Dạ Shop đã nhắn tin báo giá chi tiết cho bạn qua hộp thư ạ!"},
    )
    assert pr.status_code == 200

    hd = client.post(
        "/api/v1/shops/fb_shop/facebook/comments/fb_c_101/hide",
        headers=hdrs,
        json={"is_hidden": True},
    )
    assert hd.status_code == 200
    assert hd.json()["review"]["is_hidden"] is True


def test_website_2way_bridge_push_pull_hmac_callback_and_retry():
    """Website REST Bridge: SSRF check, secret mask, review push, HMAC callback, retry."""
    client, db, _hdrs = _make_client_and_owner()
    db.create_pilot_shop(slug="web_shop", name="Web Own", shop_type="website", owner_id=1)
    db.upsert_user(
        email="owner@ecom.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner One",
        role="owner",
        allowed_shops=["web_shop"],
    )
    tok = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    ).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    # SSRF block on loopback URL
    bad_cfg = client.put(
        "/api/v1/shops/web_shop/website-bridge",
        headers=hdrs,
        json={"reply_webhook_url": "http://127.0.0.1:9000/hook"},
    )
    assert bad_cfg.status_code == 400

    # Valid HTTPS bridge config
    good_cfg = client.put(
        "/api/v1/shops/web_shop/website-bridge",
        headers=hdrs,
        json={
            "pull_url": "https://example.com/api/reviews",
            "reply_webhook_url": "https://example.com/api/ecom-callback",
            "reply_webhook_secret": "super_secret_hmac_key_123",
        },
    )
    assert good_cfg.status_code == 200
    assert good_cfg.json()["reply_webhook_secret_configured"] is True
    assert good_cfg.json()["reply_webhook_secret"] == ""  # Masked!

    # Create Shop API key & push review via /api/v1/bridge/{slug}/reviews
    key_resp = client.post(
        "/api/v1/shops/web_shop/api-keys",
        headers=hdrs,
        json={"name": "Web Prod Key"},
    )
    assert key_resp.status_code in (200, 201)
    api_key = key_resp.json()["api_key"]

    push_res = client.post(
        "/api/v1/bridge/web_shop/reviews",
        headers={"X-API-Key": api_key},
        json={
            "reviews": [
                {
                    "review_id": "w_1",
                    "product": "Áo mưa bộ",
                    "rating": 2,
                    "text": "Áo bị thấm nước qua đường may cổ áo",
                }
            ],
            "analyzer_method": "b1_rule",
        },
    )
    assert push_res.status_code == 200
    assert push_res.json()["inserted_count"] == 1

    # Draft reply (with official URL allowed by Website relaxed G3) & mark SENT -> auto HMAC webhook
    draft_resp = client.post(
        "/api/v1/reviews/w_1/reply-draft",
        headers=hdrs,
        params={"scenario_tag": "web_shop", "mode": "template", "intent": "apologize_exchange"},
    )
    assert draft_resp.status_code == 200, draft_resp.text
    reply_id = draft_resp.json()["reply_id"]

    sent_calls = []

    def _fake_post(url, data=None, headers=None, timeout=8):
        sent_calls.append({"url": url, "data": data, "headers": headers})
        return SimpleNamespace(status_code=500, text="Temporary downstream error")

    with patch("ecomreview.api.main.requests.post", side_effect=_fake_post):
        mark = client.post(
            f"/api/v1/reviews/replies/{reply_id}/status",
            headers=hdrs,
            json={"status": "SENT"},
        )
    assert mark.status_code == 200
    assert len(sent_calls) == 1
    sig_hdr = sent_calls[0]["headers"]["X-EcomReview-Signature"]
    expected_sig = (
        "sha256="
        + hmac.new(b"super_secret_hmac_key_123", sent_calls[0]["data"], hashlib.sha256).hexdigest()
    )
    assert sig_hdr == expected_sig

    # Failed log can be retried and succeeds
    logs = client.get("/api/v1/shops/web_shop/website-bridge/delivery-logs", headers=hdrs).json()[
        "logs"
    ]
    assert len(logs) == 1
    assert logs[0]["status"] == "FAILED"
    log_id = logs[0]["id"]

    with patch(
        "ecomreview.api.main.requests.post",
        return_value=SimpleNamespace(status_code=200, text='{"ok":true}'),
    ):
        retried = client.post(
            f"/api/v1/shops/web_shop/website-bridge/delivery-logs/{log_id}/retry",
            headers=hdrs,
        )
    assert retried.status_code == 200
    assert retried.json()["status"] == "SENT"

    # Pull-mode website replies endpoint returns SENT replies
    pulled_reps = client.get(
        "/api/v1/bridge/web_shop/replies", headers={"X-API-Key": api_key}
    ).json()
    assert pulled_reps["count"] == 1
    assert pulled_reps["replies"][0]["review_id"] == "w_1"


def test_offline_branches_qr_public_feedback_export_templates_and_cskh_rbac():
    """Offline branches, QR SVG, public form, CSV/XLSX export, templates & CSKH RBAC."""
    client, db, _hdrs = _make_client_and_owner()
    other_owner = db.upsert_user(
        email="other_owner@ecom.vn",
        password_hash=hash_password("OtherPass123!"),
        full_name="Other Owner",
        role="owner",
        allowed_shops=["foreign_c"],
    )
    db.create_pilot_shop(slug="off_a", name="Store A", shop_type="offline_store", owner_id=1)
    db.create_pilot_shop(slug="shp_b", name="Shopee B", shop_type="shopee", owner_id=1)
    db.create_pilot_shop(
        slug="foreign_c", name="Foreign C", shop_type="shopee", owner_id=other_owner["id"]
    )
    db.upsert_user(
        email="owner@ecom.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner One",
        role="owner",
        allowed_shops=["off_a", "shp_b"],
    )
    tok = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@ecom.vn", "password": "OwnerPass123!"},
    ).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    # 1. Create offline branch & download SVG QR
    br = client.post(
        "/api/v1/shops/off_a/branches",
        headers=hdrs,
        json={"branch_name": "Chi nhánh Cầu Giấy", "address": "123 Cầu Giấy, HN"},
    )
    assert br.status_code == 201
    branch = br.json()
    qr_token = branch["qr_token"]

    svg_resp = client.get(f"/api/v1/shops/off_a/branches/{branch['id']}/qr.svg", headers=hdrs)
    assert svg_resp.status_code == 200
    assert "image/svg+xml" in svg_resp.headers["content-type"]
    assert "<svg" in svg_resp.text

    # 2. Public Counter QR feedback GET + POST
    pub_info = client.get(f"/api/v1/public/feedback/{qr_token}")
    assert pub_info.status_code == 200
    assert pub_info.json()["branch_name"] == "Chi nhánh Cầu Giấy"

    pub_sub = client.post(
        f"/api/v1/public/feedback/{qr_token}",
        json={
            "rating": 2,
            "text": "Áo hơi chật size và nhân viên quầy tư vấn hơi vội",
            "customer_contact": "0912345678",
            "customer_name": "Anh Tuấn",
        },
    )
    assert pub_sub.status_code == 201
    rid = pub_sub.json()["review_id"]

    revs = client.get(
        "/api/v1/reviews?scenario_tag=off_a&branch_name=Chi nhánh Cầu Giấy", headers=hdrs
    ).json()
    assert revs["count"] == 1
    assert revs["reviews"][0]["customer_contact"] == "0912345678"
    assert revs["reviews"][0]["branch_name"] == "Chi nhánh Cầu Giấy"

    # Draft reply on offline store + CSV & XLSX export
    off_draft = client.post(
        f"/api/v1/reviews/{rid}/reply-draft",
        headers=hdrs,
        params={"scenario_tag": "off_a", "mode": "template", "intent": "apologize_exchange"},
    )
    assert off_draft.status_code == 200, off_draft.text
    csv_exp = client.get("/api/v1/shops/off_a/replies/export?format=csv", headers=hdrs)
    assert csv_exp.status_code == 200
    assert "Chi nhánh Cầu Giấy" in csv_exp.text

    xlsx_exp = client.get("/api/v1/shops/off_a/replies/export?format=xlsx", headers=hdrs)
    assert xlsx_exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_exp.content))
    assert wb["Replies"].max_row >= 2

    # 3. Quick Reply Templates CRUD
    tpl = client.post(
        "/api/v1/shops/off_a/reply-templates",
        headers=hdrs,
        json={
            "title": "Xin lỗi đổi size tại quầy",
            "category": "size",
            "content": "Dạ mời anh ghé lại chi nhánh để đổi size miễn phí trong 7 ngày ạ.",
        },
    )
    assert tpl.status_code == 201
    tid = tpl.json()["id"]
    assert (
        len(client.get("/api/v1/shops/off_a/reply-templates", headers=hdrs).json()["templates"])
        == 1
    )
    client.patch(
        f"/api/v1/shops/off_a/reply-templates/{tid}",
        headers=hdrs,
        json={"title": "Đổi size VIP"},
    )
    assert (
        client.delete(f"/api/v1/shops/off_a/reply-templates/{tid}", headers=hdrs).status_code == 200
    )

    # 4. Owner Many-to-Many CSKH provisioning: multi-shop allowed, foreign shop 403
    cskh_ok = client.post(
        "/api/v1/team/users",
        headers=hdrs,
        json={
            "email": "cskh_multi@ecom.vn",
            "password": "CskhPass123!",
            "full_name": "CSKH Multi",
            "role": "cskh",
            "allowed_shops": ["off_a", "shp_b"],
        },
    )
    assert cskh_ok.status_code == 200
    assert set(cskh_ok.json()["allowed_shops"]) == {"off_a", "shp_b"}

    cskh_bad = client.post(
        "/api/v1/team/users",
        headers=hdrs,
        json={
            "email": "cskh_evil@ecom.vn",
            "password": "CskhPass123!",
            "full_name": "CSKH Evil",
            "role": "cskh",
            "allowed_shops": ["off_a", "foreign_c"],
        },
    )
    assert cskh_bad.status_code == 403


# CreBy: MenBoyBMN
