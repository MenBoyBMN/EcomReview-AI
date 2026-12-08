"""Stage 2 tests: 4-layer AI optimization (Batch, Hybrid Routing, Redis Gate, Normalized Cache)."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from ecomreview.analyze.a1_gemini import A1GeminiAnalyzer
from ecomreview.analyze.ai_resilience import RedisConcurrencyGate
from ecomreview.analyze.b1_rule import B1RuleAnalyzer
from ecomreview.analyze.cache_store import (
    ABSAAnalysisCache,
    build_normalized_cache_key,
    normalize_cache_text,
)
from ecomreview.analyze.factory import AutoAnalyzer, get_analyzer
from ecomreview.analyze.hybrid_router import should_use_rule_fast_path
from ecomreview.billing.quota_service import EngineQuotaGuard
from ecomreview.schemas import (
    Aspect,
    AspectOpinion,
    BatchReviewItemResult,
    Polarity,
)


def _mock_batch_client(call_counter: dict[str, int], force_fail_ids: set[str] | None = None):
    """Build a fake google-genai client returning valid BatchReviewAnalysis JSON."""
    client = MagicMock()

    def _generate_content(model, contents, config):
        call_counter["calls"] += 1
        # Extract review_item ids from XML prompt
        import re

        ids = re.findall(r'<review_item id="([^"]+)">', contents)
        if force_fail_ids and any(rid in force_fail_ids for rid in ids) and len(ids) > 2:
            # Simulate malformed/partial batch so self-healing split runs
            ids = [rid for rid in ids if rid not in force_fail_ids][:1]
        out_items = []
        for rid in ids:
            out_items.append(
                BatchReviewItemResult(
                    review_id=rid,
                    overall_sentiment=Polarity.NEG,
                    opinions=[
                        AspectOpinion(
                            aspect=Aspect.WATERPROOF,
                            polarity=Polarity.NEG,
                            evidence="thấm nước",
                        )
                    ],
                    informative=True,
                    intent_type="complaint",
                ).model_dump(mode="json")
            )
        payload = {"items": out_items}
        return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

    client.models.generate_content.side_effect = _generate_content
    return client


def test_layer1_batch_inference_reduces_llm_calls(tmp_path):
    """25 complex 1-star reviews with batch_size=12 should trigger only 3 LLM HTTP calls."""
    counter = {"calls": 0}
    analyzer = A1GeminiAnalyzer(
        api_key="fake-test-key",
        cache_dir=tmp_path / "cache",
    )
    analyzer._client = _mock_batch_client(counter)
    items = [
        {
            "review_id": f"r_{i}",
            "text_raw": f"Áo mặc đi mưa bị thấm nước ở nẹp khóa lần thứ {i}",
            "rating": 1,
        }
        for i in range(25)
    ]
    results, stats = analyzer.analyze_batch(
        items, batch_size=12, shop_type="shopee", enable_hybrid_routing=False
    )
    assert len(results) == 25
    assert counter["calls"] == 3
    assert stats["llm_calls"] == 3
    assert stats["llm_batch_count"] == 25
    assert stats["saved_single_calls"] == 22


def test_layer1_batch_self_healing_split_on_partial_output(tmp_path):
    """If an LLM batch skips items, analyzer automatically splits and retries missing ones."""
    counter = {"calls": 0}
    analyzer = A1GeminiAnalyzer(
        api_key="fake-test-key",
        cache_dir=tmp_path / "cache",
    )
    analyzer._client = _mock_batch_client(counter, force_fail_ids={"r_2"})
    items = [
        {"review_id": f"r_{i}", "text_raw": f"Áo bị thấm nước chi tiết {i}", "rating": 2}
        for i in range(5)
    ]
    results, stats = analyzer.analyze_batch(
        items, batch_size=5, shop_type="tiktok", enable_hybrid_routing=False
    )
    assert len(results) == 5
    # Initial batch + 2 split retries = 3 calls
    assert counter["calls"] == 3
    assert all(rid in results for rid in [f"r_{i}" for i in range(5)])


def test_layer2_hybrid_router_fast_path_vs_llm(tmp_path):
    """Simple positive 5* reviews route to B1; sarcastic/nuanced 5* & unrated FB stay on LLM."""
    b1 = B1RuleAnalyzer(enable_norm=True)
    # Clear positive 5-star review
    simple_txt = "Áo mưa dày dặn chống thấm tốt, giao hàng nhanh lắm shop"
    simple_res = b1.analyze_review(simple_txt)
    assert should_use_rule_fast_path(simple_txt, 5, simple_res, shop_type="shopee") is True

    # Nuanced contrast in 5-star review
    nuanced_txt = "Áo đẹp nhưng đường may hơi hở nước vào nhẹ"
    nuanced_res = b1.analyze_review(nuanced_txt)
    assert should_use_rule_fast_path(nuanced_txt, 5, nuanced_res, shop_type="shopee") is False

    # Sarcastic emoji/slang
    sarcastic_txt = "Chống thấm dữ lắm luôn á shop 🙄"
    sarcastic_res = b1.analyze_review(sarcastic_txt)
    assert should_use_rule_fast_path(sarcastic_txt, 5, sarcastic_res, shop_type="tiktok") is False

    # Facebook unrated Lead/Question must go to LLM for Lead vs Complaint intent
    fb_question = "Shop ơi áo này size XL còn màu xanh không tư vấn giúp mình?"
    fb_res = b1.analyze_review(fb_question)
    assert should_use_rule_fast_path(fb_question, None, fb_res, shop_type="facebook") is False


def test_layer3_redis_concurrency_gate_bounds_threads():
    """RedisConcurrencyGate enforces max_concurrent ceiling across racing threads."""
    gate = RedisConcurrencyGate("test_engine", max_concurrent=2, acquire_timeout_sec=5.0)
    active = 0
    peak = 0
    lock = threading.Lock()

    def _worker():
        nonlocal active, peak
        with gate.acquire():
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.06)
            with lock:
                active -= 1

    threads = [threading.Thread(target=_worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert peak <= 2


def test_layer4_normalized_cache_hits_minor_variants(tmp_path):
    """Whitespace, casing, emoji/punctuation variants share identical normalized cache key."""
    k1 = build_normalized_cache_key(
        "raincoat",
        "v2",
        "Áo mưa bị thấm nước ở khóa kéo!!",
        enable_norm=True,
    )
    k2 = build_normalized_cache_key(
        "raincoat",
        "v2",
        "  áo  mưa bị thấm nước ở khóa kéo...  ",
        enable_norm=True,
    )
    assert normalize_cache_text("Áo  Mưa!!") == "áo mưa"
    assert k1 == k2

    counter = {"calls": 0}
    cache = ABSAAnalysisCache(cache_dir=tmp_path / "cache")
    analyzer = A1GeminiAnalyzer(
        api_key="fake-test-key",
        cache_dir=tmp_path / "cache",
    )
    analyzer._client = _mock_batch_client(counter)
    analyzer.cache_store = cache

    # Run first review
    _, stats1 = analyzer.analyze_batch(
        [{"review_id": "v1", "text_raw": "Áo mưa bị thấm nước ở khóa kéo!!", "rating": 1}],
        enable_hybrid_routing=False,
    )
    assert counter["calls"] == 1
    assert stats1["cache_hit_count"] == 0

    # Variant should hit normalized cache with 0 LLM calls
    _, stats2 = analyzer.analyze_batch(
        [{"review_id": "v2", "text_raw": "áo   mưa bị thấm nước ở khóa kéo??", "rating": 1}],
        enable_hybrid_routing=False,
    )
    assert counter["calls"] == 1
    assert stats2["cache_hit_count"] == 1


def test_auto_analyzer_batch_skips_quota_on_fast_path(monkeypatch):
    """AutoAnalyzer.analyze_batch handles simple 5* via B1 without consuming Gemini quota."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_analyzer.cache_clear()
    auto = AutoAnalyzer()
    guard = EngineQuotaGuard({"gemini": 0, "ollama": 0})
    items = [
        {"review_id": "s1", "text_raw": "Áo mưa dày dặn chống thấm tốt giao nhanh", "rating": 5},
        {"review_id": "s2", "text_raw": "Sản phẩm quá tệ, rách khóa kéo và thấm nước", "rating": 1},
    ]
    res, stats = auto.analyze_batch(items, quota_guard=guard, shop_type="shopee")
    assert stats["fast_path_rule_count"] == 1
    assert stats["method_by_rid"]["s1"] == "b1_rule"
    assert res["s2"].overall_sentiment == Polarity.NEG


# CreBy: MenBoyBMN
