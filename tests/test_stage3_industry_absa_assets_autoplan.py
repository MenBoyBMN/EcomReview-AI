"""Tests for Stage 3: Industry-Aware ABSA, Marketing Asset Generator & Event-Driven Auto-Plan."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ecomreview.agent.marketing_assets import generate_marketing_assets_for_action
from ecomreview.agent.playbook_loader import build_industry_analyzer_prompt
from ecomreview.analyze.a1_gemini import A1GeminiAnalyzer
from ecomreview.analyze.b1_rule import B1RuleAnalyzer
from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter, tenant_job_quota
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.jobs.queue_worker import maybe_trigger_auto_plan


def _setup_stage3_app(tmp_path: Path, monkeypatch):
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
        slug="bep_nha_an",
        name="Bếp Nhà An",
        industry="fnb",
        platforms=["facebook", "shopee"],
    )
    db.upsert_user(
        email="owner@bepnhaan.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Chủ Bếp Nhà An",
        role="owner",
        allowed_shops=["bep_nha_an"],
    )
    return create_app(), db


class TestStage3IndustryAbsaAssetsAutoPlan:
    def test_industry_aware_absa_prompts_lexicon_and_cache_keys(self, tmp_path):
        prompt_fnb = build_industry_analyzer_prompt("fnb")
        assert "F&B" in prompt_fnb
        assert "Hương vị" in prompt_fnb

        # Raincoat cache key stays unchanged; non-raincoat industry gets isolated cache key
        gem_rain = A1GeminiAnalyzer(cache_dir=tmp_path / "cache", industry="raincoat")
        gem_fnb = A1GeminiAnalyzer(cache_dir=tmp_path / "cache", industry="fnb")
        assert gem_rain._compute_cache_key("Món ngon lắm") != gem_fnb._compute_cache_key(
            "Món ngon lắm"
        )

        # B1RuleAnalyzer uses industry lexicon for F&B
        b1_fnb = B1RuleAnalyzer(industry="fnb")
        res = b1_fnb.analyze_review("Phở rất ngon nhưng nước dùng bị tràn ra hộp khi ship")
        aspects = {op.aspect.value for op in res.opinions}
        assert "MATERIAL_DURABILITY" in aspects
        assert "WATERPROOF" in aspects

    def test_marketing_asset_generator_and_api_crud(self, tmp_path, monkeypatch):
        app, db = _setup_stage3_app(tmp_path, monkeypatch)
        db.update_pilot_shop_profile(
            "bep_nha_an",
            industry="fnb",
            brand_voice={
                "shop_signature": "Bếp Nhà An",
                "tone": "Ấm áp, gần gũi",
                "return_policy": "Đổi món miễn phí nếu giao nhầm/tràn",
            },
        )
        ingest_review_batch(
            db=db,
            scenario_tag="bep_nha_an",
            analyzer_method="b1_rule",
            reviews=[
                {
                    "review_id": "fb_101",
                    "platform": "facebook",
                    "rating": None,
                    "text": "Bún chả rất ngon, nguyên liệu tươi sạch sẽ, gọi 0909888777 đặt thêm",
                    "created_at": "2026-12-01",
                },
                {
                    "review_id": "shp_102",
                    "platform": "shopee",
                    "rating": 2,
                    "text": "Đồ ăn ngon nhưng nước chấm bị tràn hộp khi mang về",
                    "created_at": "2026-12-02",
                },
            ],
        )
        action_ids = db.replace_scenario_actions(
            "bep_nha_an",
            [
                {
                    "action_type": "CONTENT",
                    "is_marketing": True,
                    "title": "Quảng bá món Bún Chả chuẩn vị kèm quy trình đóng gói chống tràn mới",
                    "what_to_do": (
                        "Quay video thực tế đóng seal nắp chống tràn và chia sẻ feedback khen ngon."
                    ),
                    "why_rationale": (
                        "Khách hàng khen hương vị tươi ngon nhưng góp ý về tràn nước chấm."
                    ),
                    "how_and_when": "Đăng tải lên Facebook và Shopee Feed trong vòng 48h.",
                    "success_metric": "Tăng 15% đơn đặt mang về trong 14 ngày.",
                    "effort": "LOW",
                    "impact": "HIGH",
                    "priority_score": 3.2,
                    "insight_ids": [1],
                    "evidence_review_ids": ["fb_101", "shp_102"],
                    "critic_passed": True,
                    "critic_score": 5.0,
                    "status": "APPROVED",
                }
            ],
        )
        act_id = action_ids[0]

        # Direct call in template mode
        assets = generate_marketing_assets_for_action(
            db=db,
            action_id=act_id,
            scenario_tag="bep_nha_an",
            channel="facebook",
            use_llm=False,
        )
        assert len(assets) == 4
        assert {a["asset_type"] for a in assets} == {
            "social_post",
            "short_video_script",
            "listing_faq",
            "winback_message",
        }
        assert all("0909888777" not in a["content"] for a in assets)

        # API endpoints: POST, GET, PATCH
        client = TestClient(app, base_url="https://testserver")
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@bepnhaan.vn", "password": "OwnerPass123!"},
        )
        assert login.status_code == 200

        post_res = client.post(
            f"/api/v1/actions/{act_id}/assets",
            json={
                "scenario_tag": "bep_nha_an",
                "asset_types": ["social_post", "winback_message"],
                "channel": "facebook",
            },
        )
        assert post_res.status_code == 200
        created_assets = post_res.json()["assets"]
        assert len(created_assets) == 2
        assert created_assets[0]["channel"] == "facebook"

        list_res = client.get(f"/api/v1/actions/{act_id}/assets?scenario_tag=bep_nha_an")
        assert list_res.status_code == 200
        assert len(list_res.json()["assets"]) == 6

        patch_res = client.patch(
            f"/api/v1/marketing-assets/{created_assets[0]['id']}",
            json={"scenario_tag": "bep_nha_an", "status": "APPROVED"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["status"] == "APPROVED"

    def test_event_driven_auto_plan_and_cooldown(self, tmp_path, monkeypatch):
        app, db = _setup_stage3_app(tmp_path, monkeypatch)
        client = TestClient(app, base_url="https://testserver")
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@bepnhaan.vn", "password": "OwnerPass123!"},
        )

        # Disabled by default
        res_disabled = maybe_trigger_auto_plan(db=db, scenario_tag="bep_nha_an")
        assert res_disabled == {"triggered": False, "reason": "disabled"}

        # Enable auto_plan via alerts API
        patch_res = client.patch(
            "/api/v1/shops/bep_nha_an/alerts",
            json={
                "auto_plan_enabled": True,
                "auto_plan_cooldown_hours": 12,
                "min_rating_alert": 2,
            },
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["alert_config"]["auto_plan_enabled"] is True

        # Seed reviews so GraphRunner generates actions
        revs = [
            {
                "review_id": f"fnb_r_{i}",
                "platform": "facebook",
                "rating": 2,
                "text": "Giao đồ ăn chậm và bị tràn nước chấm quá",
                "created_at": "2026-12-01",
            }
            for i in range(5)
        ]
        ingest_review_batch(
            db=db, reviews=revs, scenario_tag="bep_nha_an", analyzer_method="b1_rule"
        )

        with patch("ecomreview.jobs.queue_worker.dispatch_alert") as mock_alert:
            mock_alert.return_value = [{"status": "SENT"}]
            res_first = maybe_trigger_auto_plan(
                db=db,
                scenario_tag="bep_nha_an",
                trigger_reason="ztest_spike",
                min_n=2,
                use_llm=False,
            )
            assert res_first["triggered"] is True
            assert res_first["actions_count"] >= 1
            assert mock_alert.called

        # Immediate second call respects cooldown
        res_cd = maybe_trigger_auto_plan(
            db=db,
            scenario_tag="bep_nha_an",
            trigger_reason="ztest_spike",
            min_n=2,
            use_llm=False,
        )
        assert res_cd == {"triggered": False, "reason": "cooldown_active"}


# CreBy: MenBoyBMN
