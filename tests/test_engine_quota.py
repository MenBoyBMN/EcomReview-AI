"""Tests for per-engine (Gemini / Ollama) monthly quota enforcement and reporting."""

import pytest
from fastapi.testclient import TestClient

from ecomreview.analyze import factory
from ecomreview.analyze.b1_rule import B1RuleAnalyzer
from ecomreview.api.main import create_app
from ecomreview.billing.quota_service import (
    EngineQuotaExceeded,
    EngineQuotaGuard,
    assert_method_quota,
    build_engine_status,
    current_month_key,
    get_engine_remaining,
    resolve_workspace_shops,
)
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.schemas import Polarity, ReviewAnalysis


class _OkEngine:
    last_used_fallback = False

    def analyze_review(self, text: str) -> ReviewAnalysis:
        return ReviewAnalysis(overall_sentiment=Polarity.NEU, opinions=[], informative=True)


@pytest.fixture
def quota_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MONTHLY_REVIEW_QUOTA", "3")
    monkeypatch.setenv("OLLAMA_MONTHLY_REVIEW_QUOTA", "2")
    monkeypatch.setenv("GEMINI_API_KEY", "k")


def _db(tmp_path):
    return DatabaseManager()


class TestEngineQuota:
    def test_remaining_and_block_when_exhausted(self, tmp_path, quota_env):
        db = _db(tmp_path)
        db.increment_monthly_usage("shop_a", current_month_key(), gemini_reviews=3, llm_reviews=3)
        rem = get_engine_remaining(db, "shop_a")
        assert rem == {"gemini": 0, "ollama": 2}
        with pytest.raises(EngineQuotaExceeded):
            assert_method_quota(db, "shop_a", "a1_gemini_v2", needed=1)
        assert_method_quota(db, "shop_a", "a1_ollama", needed=1)  # other engine still fine
        assert_method_quota(db, "shop_a", "b1_rule", needed=999)  # rule lexicon never limited

    def test_batch_larger_than_remaining_is_rejected(self, tmp_path, quota_env):
        db = _db(tmp_path)
        with pytest.raises(EngineQuotaExceeded):
            assert_method_quota(db, "shop_a", "a1_ollama", needed=5)

    def test_quota_zero_means_unlimited(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GEMINI_MONTHLY_REVIEW_QUOTA", "0")
        db = _db(tmp_path)
        db.increment_monthly_usage("shop_a", current_month_key(), gemini_reviews=10**6)
        assert get_engine_remaining(db, "shop_a")["gemini"] is None
        assert_method_quota(db, "shop_a", "a1_gemini_v2", needed=10**6)

    def test_quota_is_shared_across_shops_of_same_owner(self, tmp_path, quota_env):
        db = _db(tmp_path)
        db.upsert_user("o@x.vn", "h", "Owner", role="owner", allowed_shops=["s1", "s2"])
        assert resolve_workspace_shops(db, "s1") == ["s1", "s2"]
        db.increment_monthly_usage("s2", current_month_key(), gemini_reviews=3)
        assert get_engine_remaining(db, "s1")["gemini"] == 0

    def test_guard_reserve_and_release(self):
        guard = EngineQuotaGuard({"gemini": 1, "ollama": None})
        assert guard.try_reserve("gemini") is True
        assert guard.try_reserve("gemini") is False
        guard.release("gemini")
        assert guard.try_reserve("gemini") is True
        assert guard.try_reserve("ollama") is True

    def test_engine_status_reports_both_engines(self, tmp_path, quota_env, monkeypatch):
        monkeypatch.setattr(
            "ecomreview.billing.quota_service.check_ollama_health",
            lambda timeout_sec=0.5: {"online": True, "models": ["qwen3:4b"]},
        )
        monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")
        engines = build_engine_status({"gemini_reviews_used": 3, "ollama_reviews_used": 1})
        by_key = {e["key"]: e for e in engines}
        assert by_key["gemini"]["exhausted"] is True
        assert by_key["gemini"]["remaining"] == 0
        assert by_key["ollama"]["exhausted"] is False
        assert by_key["ollama"]["remaining"] == 1
        assert by_key["ollama"]["ready"] is True
        sys_view = build_engine_status({"gemini_reviews_used": 99}, system_scope=True)
        assert sys_view[0]["remaining"] is None and sys_view[0]["exhausted"] is False


class TestQuotaEnforcementInIngestAndApi:
    def test_ingest_blocks_exhausted_explicit_engine_but_not_rule(self, tmp_path, quota_env):
        db = _db(tmp_path)
        db.increment_monthly_usage("shop_a", current_month_key(), gemini_reviews=3)
        reviews = [{"review_id": "r1", "rating": 5, "text": "Áo mưa đẹp lắm"}]
        with pytest.raises(EngineQuotaExceeded):
            ingest_review_batch(db, reviews, "shop_a", analyzer_method="a1_gemini_v2")
        res = ingest_review_batch(db, reviews, "shop_a", analyzer_method="b1_rule")
        assert res["inserted_count"] == 1

    def test_auto_skips_exhausted_engine_and_records_per_engine_usage(
        self, tmp_path, quota_env, monkeypatch
    ):
        db = _db(tmp_path)
        db.increment_monthly_usage("shop_a", current_month_key(), gemini_reviews=3)
        engines = {
            "a1_gemini_v2": _OkEngine(),
            "a1_ollama": _OkEngine(),
            "b1_rule": B1RuleAnalyzer(),
        }
        monkeypatch.setattr(factory, "get_analyzer", lambda m="": engines[m])
        monkeypatch.setattr(factory, "check_ollama_health", lambda: {"online": True})
        monkeypatch.setattr(
            "ecomreview.ingest_service.get_analyzer",
            lambda m="": factory.AutoAnalyzer() if m == "auto" else engines[m],
        )
        reviews = [
            {"review_id": f"r{i}", "rating": 4, "text": f"Áo mưa dày dặn số {i}"} for i in range(3)
        ]
        res = ingest_review_batch(db, reviews, "shop_a", analyzer_method="auto")
        # Gemini exhausted -> Ollama (quota 2) takes 2 reviews, the 3rd falls to the rule lexicon.
        assert res["analyzer_breakdown"] == {"a1_ollama": 2, "b1_rule": 1}
        assert res["fallback_triggered"] is True
        assert any("hết hạn mức" in r for r in res["switch_reasons"])
        usage = db.get_monthly_usage(["shop_a"], current_month_key())
        assert usage["ollama_reviews_used"] == 2
        assert usage["gemini_reviews_used"] == 3  # unchanged
        assert get_engine_remaining(db, "shop_a")["ollama"] == 0

    def test_api_returns_429_and_capacity_lists_both_engines(
        self, tmp_path, quota_env, monkeypatch
    ):
        monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
        client = TestClient(create_app())
        DatabaseManager().increment_monthly_usage(
            "q_shop", current_month_key(), gemini_reviews=3, llm_reviews=3
        )
        r = client.post(
            "/api/v1/reviews/upload",
            json={
                "scenario_tag": "q_shop",
                "analyzer_method": "a1_gemini_v2",
                "reviews": [{"review_id": "x1", "rating": 5, "text": "tốt"}],
            },
        )
        assert r.status_code == 429
        assert "hết hạn mức" in r.json()["detail"]

        cap = client.get("/api/v1/system/capacity?scenario_tag=q_shop")
        assert cap.status_code == 200
        body = cap.json()
        keys = {e["key"]: e for e in body["ai_engines"]}
        assert set(keys) == {"gemini", "ollama"}
        assert keys["gemini"]["exhausted"] is True
        assert keys["gemini"]["monthly_quota"] == 3
        assert body["quota_scope"] == "workspace"

    def test_analyze_run_enforces_quota_and_tracks_unparsed(self, tmp_path, quota_env, monkeypatch):
        monkeypatch.setenv("ECOMREVIEW_TRACE_DIR", str(tmp_path / "traces"))
        db = DatabaseManager()
        for i in range(3):
            db.upsert_review_and_opinions(
                review_id=f"u_{i}",
                platform="shopee",
                shop="q_shop",
                product="sp_1",
                rating=4,
                text_raw=f"Sản phẩm dùng tốt {i}",
                text_norm=f"sản phẩm dùng tốt {i}",
                source="seed",
                scenario_tag="q_shop",
                overall_sentiment="positive",
                informative=True,
                opinions=[],
                created_at="2026-12-01",
            )
        engines = {
            "a1_gemini_v2": _OkEngine(),
            "a1_ollama": _OkEngine(),
            "b1_rule": B1RuleAnalyzer(),
        }
        monkeypatch.setattr(factory, "get_analyzer", lambda m="": engines[m])
        monkeypatch.setattr(
            "ecomreview.ingest_service.get_analyzer",
            lambda m="": factory.AutoAnalyzer() if m == "auto" else engines[m],
        )
        client = TestClient(create_app())

        # Ollama quota is 2, but there are 3 unparsed reviews -> rejected with 429
        r_over = client.post(
            "/api/v1/analyze/run",
            json={
                "scenario_tag": "q_shop",
                "analyzer_method": "a1_ollama",
                "min_n": 1,
                "async_mode": False,
            },
        )
        assert r_over.status_code == 429

        # Gemini quota is 3 -> succeeds and records 3 gemini_reviews_used
        r_ok = client.post(
            "/api/v1/analyze/run",
            json={
                "scenario_tag": "q_shop",
                "analyzer_method": "a1_gemini_v2",
                "min_n": 1,
                "async_mode": False,
            },
        )
        assert r_ok.status_code == 200
        usage = db.get_monthly_usage(["q_shop"], current_month_key())
        assert usage["gemini_reviews_used"] == 3
        assert get_engine_remaining(db, "q_shop")["gemini"] == 0


# CreBy: MenBoyBMN
