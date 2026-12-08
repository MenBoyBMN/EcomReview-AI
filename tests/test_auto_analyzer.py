"""Tests for the Auto analyzer mode (Gemini -> Ollama -> rule lexicon) and its reporting."""

from ecomreview.analyze import factory
from ecomreview.analyze.b1_rule import B1RuleAnalyzer
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.schemas import Polarity, ReviewAnalysis


class _FakeEngine:
    def __init__(self, fail: bool = False, degrade: bool = False):
        self.fail = fail
        self.degrade = degrade
        self.last_used_fallback = False
        self.calls = 0

    def analyze_review(self, text: str) -> ReviewAnalysis:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        self.last_used_fallback = self.degrade
        return ReviewAnalysis(overall_sentiment=Polarity.NEU, opinions=[], informative=True)


def _patch(monkeypatch, gemini, ollama, ollama_online=True, api_key="k"):
    rule = B1RuleAnalyzer(enable_norm=True)
    engines = {"a1_gemini_v2": gemini, "a1_ollama": ollama, "b1_rule": rule}
    monkeypatch.setattr(factory, "get_analyzer", lambda m="": engines[m])
    monkeypatch.setattr(factory, "check_ollama_health", lambda: {"online": ollama_online})
    monkeypatch.setenv("GEMINI_API_KEY", api_key)


class TestAutoAnalyzer:
    def test_prefers_gemini_when_healthy(self, monkeypatch):
        g, o = _FakeEngine(), _FakeEngine()
        _patch(monkeypatch, g, o)
        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa tốt")
        assert auto.last_method_used == "a1_gemini_v2"
        assert auto.last_switch_reasons == []
        assert o.calls == 0

    def test_switches_to_ollama_when_gemini_fails_then_cools_down(self, monkeypatch):
        g, o = _FakeEngine(fail=True), _FakeEngine()
        _patch(monkeypatch, g, o)
        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa tốt")
        assert auto.last_method_used == "a1_ollama"
        assert any("a1_gemini_v2" in r for r in auto.last_switch_reasons)
        auto.analyze_review("áo mưa tốt nữa")
        assert g.calls == 1  # cooldown prevents retrying the dead engine

    def test_silent_gemini_degradation_counts_as_failure(self, monkeypatch):
        g, o = _FakeEngine(degrade=True), _FakeEngine()
        _patch(monkeypatch, g, o)
        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa tốt")
        assert auto.last_method_used == "a1_ollama"

    def test_falls_back_to_rule_lexicon(self, monkeypatch):
        g, o = _FakeEngine(fail=True), _FakeEngine(fail=True)
        _patch(monkeypatch, g, o)
        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa chống nước tốt")
        assert auto.last_method_used == "b1_rule"
        assert auto.last_used_fallback is True

    def test_skips_gemini_without_key_and_ollama_when_offline(self, monkeypatch):
        g, o = _FakeEngine(), _FakeEngine()
        _patch(monkeypatch, g, o, ollama_online=False, api_key="")
        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa tốt")
        assert auto.last_method_used == "b1_rule"
        assert g.calls == 0 and o.calls == 0
        assert len(auto.last_switch_reasons) == 2

    def test_ingest_reports_method_used_and_switch(self, tmp_path, monkeypatch):
        g, o = _FakeEngine(), _FakeEngine()
        _patch(monkeypatch, g, o, ollama_online=False, api_key="")
        monkeypatch.setattr(
            "ecomreview.ingest_service.get_analyzer",
            lambda m="": factory.AutoAnalyzer() if m == "auto" else B1RuleAnalyzer(),
        )
        db = DatabaseManager()
        res = ingest_review_batch(
            db=db,
            reviews=[
                {"review_id": "a1", "rating": 5, "text": "Áo mưa dày đẹp lắm"},
                {"review_id": "a2", "rating": 2, "text": "Bị thấm nước ở đường may"},
            ],
            scenario_tag="auto_scen",
            analyzer_method="auto",
        )
        assert res["inserted_count"] == 2
        assert res["analyzer_method"] == "b1_rule"
        assert res["fallback_triggered"] is True
        assert res["analyzer_breakdown"] == {"b1_rule": 2}
        assert res["switch_reasons"]

    def test_skips_ollama_when_online_but_model_missing(self, monkeypatch):
        g, o = _FakeEngine(fail=True), _FakeEngine()
        rule = B1RuleAnalyzer(enable_norm=True)
        engines = {"a1_gemini_v2": g, "a1_ollama": o, "b1_rule": rule}
        monkeypatch.setattr(factory, "get_analyzer", lambda m="": engines[m])
        monkeypatch.setattr(
            factory,
            "check_ollama_health",
            lambda: {"online": True, "models": ["llama3:8b"]},
        )
        monkeypatch.setenv("GEMINI_API_KEY", "k")
        monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")

        auto = factory.AutoAnalyzer()
        auto.analyze_review("áo mưa tốt")
        assert auto.last_method_used == "b1_rule"
        assert o.calls == 0
        assert any("chưa cài model qwen3:4b" in r for r in auto.last_switch_reasons)


# CreBy: MenBoyBMN
