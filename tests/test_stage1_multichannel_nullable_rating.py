"""Tests for Stage 1: Multi-channel analytics, nullable rating, and channel-aware guardrails."""

from __future__ import annotations

import io
import os
from pathlib import Path
from unittest.mock import patch

import openpyxl
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from alembic import command
from ecomreview.agent.critic import HybridCritic
from ecomreview.agent.reply_assistant import check_reply_guardrails
from ecomreview.agent.tools_aggregator import (
    get_executive_multi_shop_summary,
    get_platform_comparison,
    get_platform_gap_stats,
)
from ecomreview.alerts.notifier import notify_critical_reviews
from ecomreview.api.auth import hash_password
from ecomreview.api.main import create_app
from ecomreview.api.rate_limit import account_lockout, rate_limiter, tenant_job_quota
from ecomreview.channels import (
    get_channel_label,
    has_marketplace_channels,
    is_marketplace_channel,
    normalize_channel,
)
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch, parse_review_file
from ecomreview.reporting import build_excel_report, build_html_report, build_weekly_digest
from ecomreview.schemas import ActionProposal, ActionType


def _setup_app(tmp_path: Path, monkeypatch):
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
        slug="shop_omni",
        name="Tiệm Bánh Omnichannel",
        industry="fnb",
        platforms=["shopee", "tiktok", "facebook"],
    )
    db.upsert_user(
        email="owner@omni.vn",
        password_hash=hash_password("OwnerPass123!"),
        full_name="Owner Omni",
        role="owner",
        allowed_shops=["shop_omni"],
    )
    return create_app(), db


class TestStage1MultichannelAndNullableRating:
    def test_channel_registry_and_policy_helpers(self):
        assert normalize_channel("FB") == "facebook"
        assert normalize_channel("TikTok Shop") == "tiktok"
        assert normalize_channel("SHP") == "shopee"
        assert normalize_channel("Google Business", default="shopee") == "shopee"
        assert is_marketplace_channel("shopee") is True
        assert is_marketplace_channel("tiktok") is True
        assert is_marketplace_channel(None) is True
        assert is_marketplace_channel("facebook") is False
        assert has_marketplace_channels(["facebook"]) is False
        assert has_marketplace_channels(["facebook", "shopee"]) is True
        assert get_channel_label("facebook") == "Facebook"
        assert get_channel_label("tiktok") == "TikTok Shop"

    def test_nullable_rating_ingestion_stats_and_reporting(self, tmp_path, monkeypatch):
        app, db = _setup_app(tmp_path, monkeypatch)

        csv_bytes = (
            "platform,product,rating,text,created_at\n"
            "facebook,Bánh kem bơ,,Bánh rất ngon nhưng rep inbox hơi chậm,2026-12-01\n"
            "facebook,Bánh kem bơ,,Giao hàng chậm quá làm chảy kem,2026-12-01\n"
            "shopee,Bánh quy hộp,5,Nhân viên nhiệt tình đóng gói sạch đẹp,2026-12-02\n"
        ).encode("utf-8-sig")
        valid, skipped = parse_review_file("fb.csv", csv_bytes, default_platform="facebook")
        assert skipped == []
        assert len(valid) == 3
        assert valid[0]["rating"] is None
        assert valid[1]["rating"] is None
        assert valid[2]["rating"] == 5

        res = ingest_review_batch(
            db=db,
            reviews=valid,
            scenario_tag="shop_omni",
            analyzer_method="b1_rule",
        )
        assert res["inserted_count"] == 3

        # Trigger critical review alert on unrated negative review
        with patch("ecomreview.alerts.notifier.dispatch_alert") as mock_disp:
            mock_disp.return_value = [{"status": "SENT"}]
            db.update_pilot_shop_alerts(
                "shop_omni",
                {"telegram_bot_token": "tok_test", "telegram_chat_id": "123"},
            )
            alerts_sent = notify_critical_reviews(
                db=db,
                scenario_tag="shop_omni",
                reviews=[
                    {
                        "review_id": "fb_neg_1",
                        "platform": "facebook",
                        "rating": None,
                        "overall_sentiment": "negative",
                        "text": "Rep inbox quá chậm",
                    }
                ],
            )
            assert len(alerts_sent) == 1
            assert "không kèm sao" in mock_disp.call_args.kwargs["title"]

        client = TestClient(app, base_url="https://testserver")
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@omni.vn", "password": "OwnerPass123!"},
        )
        assert login.status_code == 200

        # Overview stats reflect facebook/shopee and rated_reviews = 1
        ov = client.get("/api/v1/stats/overview?scenario_tag=shop_omni")
        assert ov.status_code == 200
        ov_data = ov.json()
        assert ov_data["total_reviews"] == 3
        assert ov_data["rated_reviews"] == 1
        assert ov_data["unrated_reviews"] == 2
        assert ov_data["avg_rating"] == 5.0
        assert ov_data["platform_counts"]["facebook"] == 2
        assert ov_data["platform_counts"]["shopee"] == 1

        # Unrated filter on GET /api/v1/reviews preserves null rating
        rev_res = client.get("/api/v1/reviews?scenario_tag=shop_omni&unrated_only=true")
        assert rev_res.status_code == 200
        rev_items = rev_res.json()["reviews"]
        assert len(rev_items) == 2
        assert all(item["rating"] is None for item in rev_items)

        # Single-shop-type invariance: profile enforces 1 canonical shop_type per shop
        prof_res = client.patch(
            "/api/v1/shops/shop_omni/profile",
            json={"platforms": ["tiktok"]},
        )
        assert prof_res.status_code == 200
        assert prof_res.json()["shop_type"] == "tiktok"
        assert prof_res.json()["platforms"] == ["tiktok"]

        # Reporting works cleanly with non-Shopee/TikTok channels & nullable ratings
        xlsx_bytes = build_excel_report("shop_omni", db=db)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        assert len(wb.sheetnames) == 6
        wb.close()
        html_str = build_html_report("shop_omni", db=db)
        assert "Báo Cáo Phân Tích" in html_str
        digest = build_weekly_digest("shop_omni", db=db)
        assert digest["metrics"]["total_reviews"] == 3

    def test_dynamic_channel_comparison_and_executive_summary(self, tmp_path):
        db = DatabaseManager()
        db.create_pilot_shop(
            slug="clinic_a",
            name="Phòng khám A",
            industry="services",
            platforms=["facebook", "shopee"],
        )
        batch = []
        for i in range(6):
            batch.append(
                {
                    "review_id": f"fb_{i}",
                    "platform": "facebook",
                    "rating": None,
                    "text": "Tư vấn qua inbox chậm quá",
                    "overall_sentiment": "negative",
                    "opinions": [
                        {
                            "aspect": "CUSTOMER_SERVICE",
                            "polarity": "negative",
                            "evidence": "inbox chậm quá",
                        }
                    ],
                }
            )
            batch.append(
                {
                    "review_id": f"shp_{i}",
                    "platform": "shopee",
                    "rating": 5,
                    "text": "Nhân viên tư vấn rất nhiệt tình",
                    "overall_sentiment": "positive",
                    "opinions": [
                        {
                            "aspect": "CUSTOMER_SERVICE",
                            "polarity": "positive",
                            "evidence": "tư vấn rất nhiệt tình",
                        }
                    ],
                }
            )
        ingest_review_batch(
            db=db, reviews=batch, scenario_tag="clinic_a", analyzer_method="b1_rule"
        )

        comp = get_platform_comparison(scenario_tag="clinic_a", min_n=5, db=db)
        assert len(comp) == 1
        assert {comp[0]["channel_a"], comp[0]["channel_b"]} == {"facebook", "shopee"}
        assert comp[0]["gap_pct"] == 100.0
        assert comp[0]["higher_platform"] == "facebook"

        gaps = get_platform_gap_stats(scenario_tag="clinic_a", min_n=5, db=db)
        assert len(gaps) == 1
        assert gaps[0]["higher_platform"] == "facebook"

        exec_sum = get_executive_multi_shop_summary(
            shop_slugs=["clinic_a"],
            shop_meta={"clinic_a": {"name": "Phòng khám A", "industry": "services"}},
            db=db,
        )
        assert exec_sum["channel_summary"]["facebook"]["reviews"] == 6
        assert exec_sum["channel_summary"]["shopee"]["reviews"] == 6
        assert exec_sum["portfolio"]["portfolio_avg_rating"] == 5.0
        # Unrated negative reviews count towards pending CSKH SLA
        assert exec_sum["shops"][0]["low_star_total"] == 6

    def test_channel_aware_guardrails_r7_and_g2_g3(self):
        # Marketplace mode stays strict on off-platform links/phones
        rep_mkt = check_reply_guardrails(
            "Shop xin lỗi về tư vấn chậm, bạn gọi 0912345678 hoặc nhắn Zalo cá nhân nhé ạ.",
            ["CUSTOMER_SERVICE"],
            platform="shopee",
        )
        assert not rep_mkt.passed
        assert any("G3" in v for v in rep_mkt.violations)

        # Direct/owned channel allows official hotline/link while still blocking 5-star bribery
        rep_direct_ok = check_reply_guardrails(
            "Quán xin lỗi về tư vấn chậm, bạn vui lòng gọi hotline 0912345678 "
            "hoặc xem https://tiembanh.vn nhé ạ.",
            ["CUSTOMER_SERVICE"],
            platform="facebook",
        )
        assert rep_direct_ok.passed, rep_direct_ok.violations

        rep_direct_bribe = check_reply_guardrails(
            "Quán xin lỗi về tư vấn chậm, bên mình sẽ tặng tiền đổi 5 sao cho bạn nhé ạ.",
            ["CUSTOMER_SERVICE"],
            platform="facebook",
        )
        assert not rep_direct_bribe.passed
        assert any("G2" in v for v in rep_direct_bribe.violations)

        # HybridCritic R7 allows official Zalo/hotline on owned channels but blocks bribery
        ins = [
            {
                "insight_id": 1,
                "aspect": "CUSTOMER_SERVICE",
                "statement": "Có 5/10 phản hồi chê (50.0%).",
                "numbers": {"neg_count": 5, "total": 10, "neg_pct": 50.0},
                "evidence_ids": ["fb_1", "fb_2"],
            }
        ]
        prop_zalo = ActionProposal(
            action_id="act_001",
            action_type=ActionType.CUSTOMER_CARE,
            is_marketing=True,
            title="Chăm sóc khách qua Zalo OA",
            what_to_do="Hướng dẫn khách nhắn zalo cá nhân để nhận hoàn tiền hoặc gọi CSKH.",
            why_rationale="Có 5/10 phản hồi chê (50.0%).",
            how_and_when="Triển khai trong vòng 24h.",
            success_metric="Giảm 20% khiếu nại.",
            insight_ids=[1],
            evidence_review_ids=["fb_1", "fb_2"],
        )
        assert HybridCritic(channels=["shopee"]).evaluate([prop_zalo], ins).passed is False
        assert HybridCritic(channels=["facebook"]).evaluate([prop_zalo], ins).passed is True

        prop_bribe = prop_zalo.model_copy(
            update={"what_to_do": "Nhắn khách tặng tiền đổi 5 sao trên Facebook."}
        )
        assert HybridCritic(channels=["facebook"]).evaluate([prop_bribe], ins).passed is False

    def test_alembic_0010_and_0011_migrate_cleanly(self):
        pg_url = os.environ["DATABASE_URL"]
        sa_url = pg_url.replace("postgresql://", "postgresql+psycopg://", 1)
        repo_root = Path(__file__).resolve().parents[1]
        cfg = Config(str(repo_root / "alembic.ini"))
        cfg.set_main_option("script_location", str(repo_root / "alembic"))
        cfg.set_main_option("sqlalchemy.url", sa_url)
        command.upgrade(cfg, "head")
        db = DatabaseManager()
        with db.get_connection(read_only=False) as conn:
            tables = {
                r["table_name"]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                ).fetchall()
            }
            assert "marketing_assets" in tables
            assert {
                "user_shop_assignments",
                "fb_messenger_threads",
                "website_bridge_configs",
                "offline_branches",
                "cskh_reply_templates",
            }.issubset(tables)
            conn_cols = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'shop_marketplace_connections'"
                ).fetchall()
            }
            assert "config_json" in conn_cols


# CreBy: MenBoyBMN
