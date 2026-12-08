"""Unit tests for Addon 11: UnifiedLLMClient (Gemini + Ollama), Self-Healing & YAML Lexicon."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ecomreview.llm_provider import (
    EngineMode,
    UnifiedLLMClient,
    check_ollama_health,
    is_agent_llm_enabled,
)
from ecomreview.normalize import load_social_lexicon, normalize_social_text
from ecomreview.schemas import Aspect, Polarity, ReviewAnalysis


class _DummyResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict[str, Any]:
        return self._payload


def test_ollama_self_healing_retry_succeeds_on_second_attempt() -> None:
    """Verify UnifiedLLMClient repairs invalid JSON on attempt 0 and succeeds on attempt 1."""
    calls: list[dict[str, Any]] = []

    def fake_post(url: str, json: dict[str, Any], timeout: int = 30) -> _DummyResponse:
        calls.append(json)
        if len(calls) == 1:
            # First attempt returns malformed JSON missing required fields
            return _DummyResponse({"message": {"content": '{"overall_sentiment": "INVALID_POL"}'}})
        # Second attempt returns valid ReviewAnalysis JSON after self-healing prompt
        valid_json = (
            '{"overall_sentiment": "negative", "informative": true, '
            '"opinions": [{"aspect": "WATERPROOF", "polarity": "negative", '
            '"evidence": "đi mưa bị thấm nước"}]}'
        )
        return _DummyResponse({"message": {"content": valid_json}})

    client = UnifiedLLMClient(
        mode=EngineMode.OLLAMA_LOCAL,
        ollama_model="qwen3:4b",
        max_self_heal_retries=2,
        http_post_fn=fake_post,
    )
    res = client.generate_structured(
        prompt="Áo đi mưa bị thấm nước",
        schema_cls=ReviewAnalysis,
    )

    assert len(calls) == 2
    assert calls[0]["model"] == "qwen3:4b"
    assert calls[0]["think"] is False
    assert calls[0]["options"]["num_ctx"] == 2048
    assert calls[0]["options"]["num_predict"] == 384
    assert calls[0]["keep_alive"] == "10m"
    assert res.overall_sentiment == Polarity.NEG
    assert res.opinions[0].aspect == Aspect.WATERPROOF


def test_ollama_offline_graceful_fallback_to_b1() -> None:
    """When local Ollama server is unreachable, UnifiedLLMClient trips cooldown & falls back."""
    attempts = 0

    def failing_post(url: str, json: dict[str, Any], timeout: float = 45) -> _DummyResponse:
        nonlocal attempts
        attempts += 1
        raise ConnectionError("Ollama local server not running")

    client = UnifiedLLMClient(
        mode=EngineMode.OLLAMA_LOCAL,
        http_post_fn=failing_post,
        ollama_offline_cooldown_sec=30.0,
    )
    res1 = client.generate_structured(
        prompt="Áo mưa dày dặn chống thấm rất tốt",
        schema_cls=ReviewAnalysis,
        raw_review_for_fallback="Áo mưa dày dặn chống thấm rất tốt",
    )
    res2 = client.generate_structured(
        prompt="Đường may chắc chắn lắm",
        schema_cls=ReviewAnalysis,
        raw_review_for_fallback="Đường may chắc chắn lắm",
    )
    assert isinstance(res1, ReviewAnalysis)
    assert isinstance(res2, ReviewAnalysis)
    assert res1.overall_sentiment == Polarity.POS
    assert client.last_used_fallback is True
    assert attempts == 1


def test_load_social_lexicon_yaml_and_health_check() -> None:
    """Verify YAML social lexicon loads new slang ('xịn' -> 'chất lượng tốt') & health check."""
    info = load_social_lexicon("knowledge/vn_social_lexicon.yaml")
    assert info["loaded"] is True
    assert info["teencode_count"] >= 48

    norm = normalize_social_text("Áo mưa xịn lắm nha sop", enable=True)
    assert "chất lượng tốt" in norm
    assert "shop" in norm

    health = check_ollama_health(base_url="http://127.0.0.1:59999", timeout_sec=0.2)
    assert health["online"] is False

    csv_path = Path("results/addon_local_vs_cloud.csv")
    if not csv_path.exists():
        csv_path = Path("Abount_System/results/addon_local_vs_cloud.csv")
    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 2
        assert float(rows[1]["numeric_consistency_pct"]) == 100.0


def test_unified_llm_gemini_pool_and_agent_flag(monkeypatch) -> None:
    """Verify GEMINI_MODEL_POOL configuration and agent LLM env flags."""
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL_POOL", raising=False)
    client_default = UnifiedLLMClient(mode=EngineMode.GEMINI_CLOUD)
    assert client_default.gemini_model == "gemini-4-hydrogen"
    assert client_default.gemini_model_pool == [
        "gemini-4-hydrogen",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-3.1-flash-lite",
    ]

    monkeypatch.setenv("GEMINI_MODEL_POOL", "gemini-3.5-flash-lite,gemini-flash-latest")
    client_custom = UnifiedLLMClient(mode=EngineMode.GEMINI_CLOUD)
    assert client_custom.gemini_model_pool == ["gemini-3.5-flash-lite", "gemini-flash-latest"]

    monkeypatch.setenv("DEMO_CACHE_MODE", "false")
    monkeypatch.setenv("ECOMREVIEW_AGENT_LLM_ENABLED", "true")
    assert is_agent_llm_enabled() is True


def test_gemini_cloud_falls_back_to_ollama_for_reply_draft(monkeypatch) -> None:
    """When Gemini Cloud is unavailable for non-ABSA schemas, fall back to local Ollama."""
    from ecomreview.schemas import ReplyDraft

    calls: list[dict[str, Any]] = []

    def fake_post(url: str, json: dict[str, Any], timeout: float = 45) -> _DummyResponse:
        calls.append(json)
        return _DummyResponse(
            {
                "message": {
                    "content": (
                        '{"reply_text": "Dạ Shop xin lỗi về vấn đề chống thấm và sẽ hỗ trợ ạ.", '
                        '"addressed_aspects": ["WATERPROOF"]}'
                    )
                }
            }
        )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        "ecomreview.llm_provider.check_ollama_health",
        lambda base_url=None, timeout_sec=1.5: {"online": True, "models": ["qwen3:4b"]},
    )

    client = UnifiedLLMClient(
        mode=EngineMode.GEMINI_CLOUD,
        api_key="",  # Force Gemini Cloud unavailable path
        ollama_model="qwen3:4b",
        http_post_fn=fake_post,
    )
    draft = client.generate_structured(
        prompt="Viết phản hồi CSKH cho đánh giá bị thấm nước.",
        schema_cls=ReplyDraft,
    )
    assert len(calls) == 1
    assert "Shop xin lỗi" in draft.reply_text
    assert draft.addressed_aspects == [Aspect.WATERPROOF]


def test_ollama_expands_tokens_for_action_plan_batch() -> None:
    """ActionPlanBatch should automatically expand num_ctx and num_predict on Ollama."""
    from ecomreview.schemas import ActionPlanBatch

    calls: list[dict[str, Any]] = []

    def fake_post(url: str, json: dict[str, Any], timeout: float = 45) -> _DummyResponse:
        calls.append(json)
        return _DummyResponse({"message": {"content": '{"proposals": []}'}})

    client = UnifiedLLMClient(
        mode=EngineMode.OLLAMA_LOCAL,
        ollama_model="qwen3:4b",
        http_post_fn=fake_post,
    )
    batch = client.generate_structured(prompt="Tạo đề xuất", schema_cls=ActionPlanBatch)
    assert batch.proposals == []
    assert len(calls) == 1
    assert calls[0]["options"]["num_ctx"] >= 4096
    assert calls[0]["options"]["num_predict"] >= 1536


# CreBy: MenBoyBMN
