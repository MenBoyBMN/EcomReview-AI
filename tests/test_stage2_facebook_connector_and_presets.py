"""Tests for Stage 2: Two-way Facebook connector, 3-channel registry, and CSV presets."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter, tenant_job_quota
from ecomreview.connectors.facebook import FacebookPageConnector
from ecomreview.connectors.factory import (
    OAUTH_PLATFORMS,
    SUPPORTED_PLATFORMS,
    get_connector_class,
)
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import build_import_template_csv, parse_review_file


def _setup_stage2_app(tmp_path: Path, monkeypatch):
    rate_limiter.reset()
    account_lockout.reset()
    tenant_job_quota.reset()
    monkeypatch.setenv("ECOMREVIEW_ENV", "production")
    monkeypatch.setenv("ECOMREVIEW_JWT_SECRET", "super-strong-pilot-jwt-secret-key-32bytes")
    monkeypatch.setenv("ECOMREVIEW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ECOMREVIEW_CORS_ORIGINS", "https://pilot.ecomreview.vn")
    monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setenv("ECOMREVIEW_QUEUE_DISABLE", "true")
    monkeypatch.delenv("ECOMREVIEW_API_KEY", raising=False)
    db = DatabaseManager()
    db.create_pilot_shop(
        slug="cafe_saigon",
        name="Cà Phê Sài Gòn",
        industry="fnb",
        platforms=["shopee", "tiktok", "facebook"],
    )
    db.upsert_user(
        email="owner@cafesaigon.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Chủ quán Cafe",
        role="owner",
        allowed_shops=["cafe_saigon"],
    )
    return create_app(), db


class TestStage2TwoWayChannelsAndPresets:
    def test_only_two_way_channels_enabled_and_removed_ones_rejected(self, tmp_path, monkeypatch):
        assert SUPPORTED_PLATFORMS == ("shopee", "tiktok", "facebook")
        assert OAUTH_PLATFORMS == ("shopee", "tiktok")
        for plat in ("google_maps", "google_sheets", "lazada", "zalo", "offline_survey"):
            try:
                get_connector_class(plat)
                raise AssertionError(f"Expected ValueError for removed platform {plat}")
            except ValueError:
                pass

        app, _ = _setup_stage2_app(tmp_path, monkeypatch)
        client = TestClient(app, base_url="https://testserver")
        ch_res = client.get("/api/v1/channels")
        assert ch_res.status_code == 200
        assert [c["code"] for c in ch_res.json()["channels"]] == ["shopee", "tiktok", "facebook"]

        # Removed public feedback form / QR endpoints return 404
        assert client.get("/api/v1/public/shops/cafe_saigon/feedback-form").status_code == 404

    def test_facebook_two_way_connector_and_manual_api(self, tmp_path, monkeypatch):
        app, _ = _setup_stage2_app(tmp_path, monkeypatch)

        with (
            patch("ecomreview.connectors.facebook.requests.get") as mock_fb_get,
            patch("ecomreview.connectors.facebook.requests.post") as mock_fb_post,
        ):
            r1 = MagicMock()
            r1.json.return_value = {
                "data": [
                    {
                        "created_time": "2026-12-01T08:00:00+0000",
                        "recommendation_type": "positive",
                        "review_text": "Không gian quán rất chill!",
                        "open_graph_story": {"id": "story_1"},
                    }
                ]
            }
            r1.raise_for_status = lambda: None
            r2 = MagicMock()
            r2.json.return_value = {
                "data": [
                    {
                        "id": "post_1",
                        "message": "Menu mới",
                        "comments": {
                            "data": [
                                {
                                    "id": "cm_1",
                                    "message": "Trà đào hơi ngọt bạn ơi",
                                    "created_time": "2026-12-02T09:00:00+0000",
                                }
                            ]
                        },
                    }
                ]
            }
            r2.raise_for_status = lambda: None
            mock_fb_get.side_effect = [r1, r2]

            fb = FacebookPageConnector(page_id="123456789", access_token="fb_tok_123")
            assert fb.supports_reply is True
            fb_revs = fb.fetch_reviews()
            assert len(fb_revs) == 2
            assert fb_revs[0]["rating"] == 5
            assert fb_revs[1]["rating"] is None

            mock_fb_post.return_value.json.return_value = {"id": "reply_1"}
            mock_fb_post.return_value.raise_for_status = lambda: None
            post_res = fb.post_reply("fb_cm_1", "Cảm ơn bạn đã góp ý!")
            assert post_res["status"] == "sent"

        client = TestClient(app, base_url="https://testserver")
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@cafesaigon.vn", "password": "OwnerPass123!"},
        )
        fb_save = client.post(
            "/api/v1/shops/cafe_saigon/connectors/facebook/manual",
            json={
                "external_shop_id": "123456789",
                "access_token": "fb_page_access_token_123",
            },
        )
        assert fb_save.status_code == 200

        # Non-OAuth Facebook rejects /authorize cleanly
        bad_oauth = client.post(
            "/api/v1/shops/cafe_saigon/connectors/facebook/authorize",
            json={"redirect_url": "https://pilot.ecomreview.vn/callback"},
        )
        assert bad_oauth.status_code == 400

    def test_three_channel_csv_presets_and_templates(self, tmp_path, monkeypatch):
        app, _ = _setup_stage2_app(tmp_path, monkeypatch)
        client = TestClient(app, base_url="https://testserver")

        presets_res = client.get("/api/v1/reviews/import-presets")
        assert presets_res.status_code == 200
        preset_keys = {p["preset"] for p in presets_res.json()["presets"]}
        assert preset_keys == {"generic", "facebook_export"}

        for p_key in ("generic", "facebook_export"):
            tpl = build_import_template_csv(p_key)
            valid, skipped = parse_review_file(f"{p_key}.csv", tpl, preset=p_key)
            assert skipped == []
            assert len(valid) >= 1

        dl = client.get("/api/v1/reviews/import-template?preset=facebook_export")
        assert dl.status_code == 200
        assert "text/csv" in dl.headers["content-type"]


# CreBy: MenBoyBMN
