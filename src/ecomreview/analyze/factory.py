"""Factory module providing dynamic instantiation and caching of ABSA analyzers."""

from __future__ import annotations

import logging
import os
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from ecomreview.agent.playbook_loader import build_industry_analyzer_prompt, normalize_industry
from ecomreview.analyze.a1_gemini import A1GeminiAnalyzer, post_validate_evidence
from ecomreview.analyze.ai_resilience import RedisConcurrencyGate
from ecomreview.analyze.b1_rule import B1RuleAnalyzer
from ecomreview.analyze.cache_store import ABSAAnalysisCache, build_normalized_cache_key
from ecomreview.analyze.hybrid_router import should_use_rule_fast_path
from ecomreview.llm_provider import (
    DEFAULT_OLLAMA_MODEL,
    EngineMode,
    UnifiedLLMClient,
    check_ollama_health,
)
from ecomreview.normalize import normalize_social_text
from ecomreview.schemas import BatchReviewAnalysis, Polarity, ReviewAnalysis
from ecomreview.security import wrap_untrusted_review

logger = logging.getLogger(__name__)

SUPPORTED_METHODS: tuple[str, ...] = ("auto", "b1_rule", "a1_gemini_v2", "a1_ollama")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_PROMPT_PATH = _PROJECT_ROOT / "prompts" / "analyzer_v2_frozen.md"
_DEFAULT_LOCAL_PROMPT_PATH = _PROJECT_ROOT / "prompts" / "analyzer_v2_local_compact.md"


def _resolve_repo_path(path_val: str | Path) -> Path:
    p = Path(path_val)
    return p if p.is_absolute() else _PROJECT_ROOT / p


class OllamaABSAAnalyzer:
    """Local Ollama ABSA analyzer adapter with SHA-256 caching and B1 fallback."""

    def __init__(
        self,
        prompt_path: str | Path | None = None,
        cache_dir: str | Path = "data/cache",
        enable_norm: bool = True,
        llm_client: UnifiedLLMClient | None = None,
        redis_client: Any = None,
        industry: str | None = None,
    ):
        self.industry = normalize_industry(industry) if industry else "raincoat"
        resolved_prompt = (
            _resolve_repo_path(prompt_path)
            if prompt_path is not None
            else (
                _DEFAULT_LOCAL_PROMPT_PATH
                if _DEFAULT_LOCAL_PROMPT_PATH.exists()
                else _DEFAULT_PROMPT_PATH
            )
        )
        self.prompt_path = resolved_prompt
        self.cache_dir = _resolve_repo_path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_store = ABSAAnalysisCache(cache_dir=self.cache_dir, redis_client=redis_client)
        self.enable_norm = enable_norm
        self.client = llm_client or UnifiedLLMClient(mode=EngineMode.OLLAMA_LOCAL)
        self._tls = threading.local()
        self._rule_fallback = B1RuleAnalyzer(enable_norm=enable_norm, industry=self.industry)
        oll_workers = max(1, min(4, int(os.getenv("OLLAMA_ANALYSIS_WORKERS", "1") or 1)))
        self._concurrency_gate = RedisConcurrencyGate(
            "ollama",
            max_concurrent=oll_workers,
            acquire_timeout_sec=15.0,
        )
        if self.industry != "raincoat" and prompt_path is None:
            self.system_prompt = build_industry_analyzer_prompt(self.industry, compact=True)
        elif self.prompt_path.exists():
            self.system_prompt = self.prompt_path.read_text(encoding="utf-8")
        else:
            self.system_prompt = "You are an expert ABSA sentiment analyzer for e-commerce."

    @property
    def last_used_fallback(self) -> bool:
        """Thread-local flag indicating whether the current thread fell back to B1."""
        return bool(getattr(self._tls, "last_used_fallback", False))

    @last_used_fallback.setter
    def last_used_fallback(self, value: bool) -> None:
        self._tls.last_used_fallback = bool(value)

    def _compute_cache_key(self, text: str) -> str:
        """Generate normalized SHA-256 hash key for local Ollama ABSA caching."""
        return build_normalized_cache_key(
            self.industry,
            "v2_compact",
            text,
            enable_norm=self.enable_norm,
        )

    def _fallback_b1(self, text: str, norm_text: str) -> ReviewAnalysis:
        """Deterministic rule fallback when local Ollama fails or is offline."""
        self.last_used_fallback = True
        return post_validate_evidence(
            self._rule_fallback.analyze_review(norm_text if self.enable_norm else text),
            text,
            norm_text,
        )

    def analyze_review(self, text: str) -> ReviewAnalysis:
        """Analyze a single customer review via local Ollama (with cache) or fallback to B1."""
        self.last_used_fallback = False
        if not text or not text.strip():
            return ReviewAnalysis(overall_sentiment=Polarity.NEU, opinions=[], informative=False)

        norm_text = normalize_social_text(text, enable=self.enable_norm)
        cache_key = self._compute_cache_key(text)

        cached_data = self.cache_store.get(cache_key)
        if cached_data is not None:
            try:
                analysis = ReviewAnalysis.model_validate(cached_data)
                return post_validate_evidence(analysis, text, norm_text)
            except Exception as exc:
                logger.warning("Ollama cache validation failed for key %s: %s.", cache_key, exc)

        wrapped = wrap_untrusted_review(norm_text if self.enable_norm else text)
        prompt = f"Vui lòng phân tích đánh giá sau và trả về JSON hợp lệ:\n{wrapped}"
        with self._concurrency_gate.acquire():
            res = self.client.generate_structured(
                prompt=prompt,
                schema_cls=ReviewAnalysis,
                system_instruction=self.system_prompt,
                raw_review_for_fallback=text,
            )
        self.last_used_fallback = self.client.last_used_fallback
        validated = post_validate_evidence(res, text, norm_text)
        if not self.last_used_fallback:
            self.cache_store.set(cache_key, validated.model_dump(mode="json"))
        return validated

    def _call_ollama_batch_chunk(
        self, chunk: list[dict[str, Any]]
    ) -> dict[str, tuple[ReviewAnalysis, str]]:
        """Send a chunk of reviews in one structured Ollama call."""
        if not chunk:
            return {}
        review_blocks = []
        for item in chunk:
            rid = str(item["review_id"])
            norm_t = str(item["norm_text"])
            wrapped = wrap_untrusted_review(norm_t if self.enable_norm else str(item["text_raw"]))
            review_blocks.append(f'<review_item id="{rid}">\n{wrapped}\n</review_item>')

        prompt = (
            "Hãy phân tích ĐỒNG THỜI các phản hồi sau đây. "
            "Trả về JSON theo schema BatchReviewAnalysis, giữ nguyên chính xác từng "
            "`review_id` và điền `intent_type` ('review'|'lead'|'complaint'|'spam').\n\n"
            + "\n".join(review_blocks)
        )
        try:
            with self._concurrency_gate.acquire():
                batch_obj = self.client.generate_structured(
                    prompt=prompt,
                    schema_cls=BatchReviewAnalysis,
                    system_instruction=self.system_prompt,
                    raw_review_for_fallback=None,
                )
        except Exception as exc:
            logger.warning("Ollama batch chunk failed: %s", exc)
            return {}

        if getattr(self.client, "last_used_fallback", False) or not isinstance(
            batch_obj, BatchReviewAnalysis
        ):
            return {}

        raw_by_id = {str(it["review_id"]): it for it in chunk}
        out: dict[str, tuple[ReviewAnalysis, str]] = {}
        for item_res in batch_obj.items:
            rid = str(item_res.review_id)
            src = raw_by_id.get(rid)
            if src is None:
                continue
            ra = ReviewAnalysis(
                overall_sentiment=item_res.overall_sentiment,
                opinions=item_res.opinions,
                informative=item_res.informative,
            )
            validated = post_validate_evidence(ra, src["text_raw"], src["norm_text"])
            out[rid] = (validated, str(item_res.intent_type or "review"))
        return out

    def analyze_batch(
        self,
        items: list[dict[str, Any]],
        *,
        batch_size: int = 8,
        shop_type: str | None = None,
        enable_hybrid_routing: bool = True,
    ) -> tuple[dict[str, ReviewAnalysis], dict[str, Any]]:
        """4-layer optimized batch ABSA inference for Ollama with hybrid routing & cache."""
        eff_batch = max(1, min(12, int(batch_size or 8)))
        results: dict[str, ReviewAnalysis] = {}
        intent_by_rid: dict[str, str] = {}
        method_by_rid: dict[str, str] = {}
        cache_hit_count = 0
        fast_path_rule_count = 0
        llm_batch_count = 0
        llm_calls = 0
        fallback_count = 0

        if not items:
            return results, {
                "cache_hit_count": 0,
                "fast_path_rule_count": 0,
                "llm_batch_count": 0,
                "llm_calls": 0,
                "fallback_count": 0,
                "saved_single_calls": 0,
                "fast_or_cached_count": 0,
                "estimated_tokens_saved_pct": 0.0,
                "intent_by_rid": {},
                "method_by_rid": {},
            }

        prepared_items: list[dict[str, Any]] = []
        cache_keys: list[str] = []
        for it in items:
            rid = str(it["review_id"])
            raw = str(it.get("text_raw") or it.get("text") or "")
            if not raw.strip():
                results[rid] = ReviewAnalysis(
                    overall_sentiment=Polarity.NEU, opinions=[], informative=False
                )
                intent_by_rid[rid] = "review"
                method_by_rid[rid] = "b1_rule"
                continue
            norm_t = normalize_social_text(raw, enable=self.enable_norm)
            ck = self._compute_cache_key(raw)
            prepared_items.append(
                {
                    "review_id": rid,
                    "text_raw": raw,
                    "norm_text": norm_t,
                    "rating": it.get("rating"),
                    "cache_key": ck,
                }
            )
            cache_keys.append(ck)

        cached_map = self.cache_store.mget_many(cache_keys)
        after_cache: list[dict[str, Any]] = []
        for it in prepared_items:
            rid = it["review_id"]
            c_payload = cached_map.get(it["cache_key"])
            if c_payload is not None:
                try:
                    ra = ReviewAnalysis.model_validate(c_payload)
                    results[rid] = post_validate_evidence(ra, it["text_raw"], it["norm_text"])
                    intent_by_rid[rid] = str(c_payload.get("intent_type") or "review")
                    method_by_rid[rid] = "a1_ollama"
                    cache_hit_count += 1
                    continue
                except Exception:
                    pass
            after_cache.append(it)

        llm_needed: list[dict[str, Any]] = []
        for it in after_cache:
            rid = it["review_id"]
            b1_res = self._fallback_b1(it["text_raw"], it["norm_text"])
            self.last_used_fallback = False
            if enable_hybrid_routing and should_use_rule_fast_path(
                it["text_raw"], it.get("rating"), b1_res, shop_type=shop_type
            ):
                results[rid] = b1_res
                intent_by_rid[rid] = "review"
                method_by_rid[rid] = "b1_rule"
                fast_path_rule_count += 1
            else:
                it["_b1_res"] = b1_res
                llm_needed.append(it)

        to_cache: dict[str, dict[str, Any]] = {}
        for start in range(0, len(llm_needed), eff_batch):
            chunk = llm_needed[start : start + eff_batch]
            llm_calls += 1
            parsed = self._call_ollama_batch_chunk(chunk)
            missing = [it for it in chunk if it["review_id"] not in parsed]
            if missing and len(chunk) > 2:
                mid = len(missing) // 2
                for sub in (missing[:mid], missing[mid:]):
                    if sub:
                        llm_calls += 1
                        parsed.update(self._call_ollama_batch_chunk(sub))

            for it in chunk:
                rid = it["review_id"]
                if rid in parsed:
                    ra, intent_val = parsed[rid]
                    results[rid] = ra
                    intent_by_rid[rid] = intent_val
                    method_by_rid[rid] = "a1_ollama"
                    llm_batch_count += 1
                    payload = ra.model_dump(mode="json")
                    payload["intent_type"] = intent_val
                    to_cache[it["cache_key"]] = payload
                else:
                    results[rid] = it["_b1_res"]
                    intent_by_rid[rid] = "review"
                    method_by_rid[rid] = "a1_ollama+b1_fallback"
                    fallback_count += 1

        if to_cache:
            self.cache_store.mset_many(to_cache)

        total_n = len(items)
        est_saved_pct = (
            round(max(0.0, min(99.0, (1.0 - (llm_calls / total_n)) * 100.0)), 1)
            if total_n > 0
            else 0.0
        )
        return results, {
            "cache_hit_count": cache_hit_count,
            "fast_path_rule_count": fast_path_rule_count,
            "llm_batch_count": llm_batch_count,
            "llm_calls": llm_calls,
            "fallback_count": fallback_count,
            "saved_single_calls": max(0, total_n - llm_calls),
            "fast_or_cached_count": cache_hit_count + fast_path_rule_count,
            "estimated_tokens_saved_pct": est_saved_pct,
            "intent_by_rid": intent_by_rid,
            "method_by_rid": method_by_rid,
        }


class AutoAnalyzer:
    """Auto mode: Gemini -> local Ollama -> Vietnamese rule lexicon, per review.

    An engine that is unavailable or silently degrades to the rule fallback is put on a short
    cooldown so a large batch does not keep paying for a dead engine. After each call the
    thread-local ``last_method_used`` / ``last_switch_reasons`` describe what actually ran.
    """

    GEMINI = "a1_gemini_v2"
    OLLAMA = "a1_ollama"
    RULE = "b1_rule"

    def __init__(self, cooldown_sec: float = 60.0, industry: str | None = None):
        self.cooldown_sec = cooldown_sec
        self.industry = normalize_industry(industry) if industry else "raincoat"
        self._lock = threading.Lock()
        self._tls = threading.local()
        self._cooldown_until: dict[str, float] = {}
        self._ollama_gate = threading.Semaphore(
            max(1, min(4, int(os.getenv("OLLAMA_ANALYSIS_WORKERS", "1") or 1)))
        )

    @property
    def last_method_used(self) -> str:
        return str(getattr(self._tls, "last_method_used", self.RULE))

    @property
    def last_switch_reasons(self) -> list[str]:
        return list(getattr(self._tls, "last_switch_reasons", []))

    @property
    def last_used_fallback(self) -> bool:
        """True when the review ended on the rule lexicon after an AI engine was tried."""
        return self.last_method_used == self.RULE and bool(self.last_switch_reasons)

    def _in_cooldown(self, engine: str) -> bool:
        with self._lock:
            return time.monotonic() < self._cooldown_until.get(engine, 0.0)

    def _trip(self, engine: str) -> None:
        with self._lock:
            self._cooldown_until[engine] = time.monotonic() + self.cooldown_sec

    def _precheck(self, engine: str) -> str | None:
        """Return a human-readable skip reason, or None when the engine looks usable."""
        if self._in_cooldown(engine):
            return "đang tạm nghỉ do lỗi gần đây"
        if engine == self.GEMINI and not os.getenv("GEMINI_API_KEY", "").strip():
            return "chưa cấu hình GEMINI_API_KEY"
        if engine == self.OLLAMA:
            health = check_ollama_health()
            if not health.get("online"):
                self._trip(engine)
                return "Ollama local không phản hồi"
            if "models" in health and health["models"] is not None:
                oll_model = os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip() or (
                    DEFAULT_OLLAMA_MODEL
                )
                installed = health["models"]
                if not any(m == oll_model or m == f"{oll_model}:latest" for m in installed):
                    self._trip(engine)
                    return f"chưa cài model {oll_model} trên Ollama"
        return None

    _QUOTA_KEYS = {GEMINI: "gemini", OLLAMA: "ollama"}

    def analyze_review(self, text: str, quota_guard: Any = None) -> ReviewAnalysis:
        reasons: list[str] = []
        for engine in (self.GEMINI, self.OLLAMA):
            skip = self._precheck(engine)
            if skip:
                reasons.append(f"{engine}: {skip}")
                continue
            quota_key = self._QUOTA_KEYS[engine]
            if quota_guard is not None and not quota_guard.try_reserve(quota_key):
                reasons.append(f"{engine}: đã hết hạn mức tháng")
                continue
            analyzer = (
                get_analyzer(engine)
                if self.industry == "raincoat"
                else get_analyzer(engine, industry=self.industry)
            )
            try:
                if engine == self.OLLAMA:
                    with self._ollama_gate:
                        res = analyzer.analyze_review(text)
                else:
                    res = analyzer.analyze_review(text)
            except Exception as exc:
                logger.warning("Auto mode: %s raised %s", engine, exc)
                self._trip(engine)
                if quota_guard is not None:
                    quota_guard.release(quota_key)
                reasons.append(f"{engine}: lỗi {type(exc).__name__}")
                continue
            if getattr(analyzer, "last_used_fallback", False):
                self._trip(engine)
                if quota_guard is not None:
                    quota_guard.release(quota_key)
                reasons.append(f"{engine}: lỗi/hết hạn mức")
                continue
            self._tls.last_method_used = engine
            self._tls.last_switch_reasons = reasons
            return res

        rule_analyzer = (
            get_analyzer(self.RULE)
            if self.industry == "raincoat"
            else get_analyzer(self.RULE, industry=self.industry)
        )
        res = rule_analyzer.analyze_review(text)
        self._tls.last_method_used = self.RULE
        self._tls.last_switch_reasons = reasons
        return res

    def analyze_batch(
        self,
        items: list[dict[str, Any]],
        *,
        quota_guard: Any = None,
        batch_size: int = 12,
        shop_type: str | None = None,
        enable_hybrid_routing: bool = True,
    ) -> tuple[dict[str, ReviewAnalysis], dict[str, Any]]:
        """Auto-mode batch inference: fast-path B1 first, then Gemini -> Ollama -> B1."""
        if not items:
            return {}, {
                "cache_hit_count": 0,
                "fast_path_rule_count": 0,
                "llm_batch_count": 0,
                "llm_calls": 0,
                "fallback_count": 0,
                "saved_single_calls": 0,
                "fast_or_cached_count": 0,
                "estimated_tokens_saved_pct": 0.0,
                "intent_by_rid": {},
                "method_by_rid": {},
                "switch_reasons": [],
            }

        rule_analyzer = (
            get_analyzer(self.RULE)
            if self.industry == "raincoat"
            else get_analyzer(self.RULE, industry=self.industry)
        )

        results: dict[str, ReviewAnalysis] = {}
        intent_by_rid: dict[str, str] = {}
        method_by_rid: dict[str, str] = {}
        fast_path_rule_count = 0
        pending: list[dict[str, Any]] = []

        # Layer 2 hybrid pre-filter so simple 4-5* reviews never consume AI engine quota.
        for it in items:
            rid = str(it["review_id"])
            raw = str(it.get("text_raw") or it.get("text") or "")
            if not raw.strip():
                results[rid] = ReviewAnalysis(
                    overall_sentiment=Polarity.NEU, opinions=[], informative=False
                )
                intent_by_rid[rid] = "review"
                method_by_rid[rid] = self.RULE
                continue
            norm_t = normalize_social_text(raw, enable=True)
            b1_res = post_validate_evidence(rule_analyzer.analyze_review(norm_t), raw, norm_t)
            if enable_hybrid_routing and should_use_rule_fast_path(
                raw, it.get("rating"), b1_res, shop_type=shop_type
            ):
                results[rid] = b1_res
                intent_by_rid[rid] = "review"
                method_by_rid[rid] = self.RULE
                fast_path_rule_count += 1
            else:
                it_copy = dict(it)
                it_copy["_b1_res"] = b1_res
                pending.append(it_copy)

        cache_hit_count = 0
        llm_batch_count = 0
        llm_calls = 0
        fallback_count = 0
        reasons: list[str] = []
        remaining = list(pending)

        for engine in (self.GEMINI, self.OLLAMA):
            if not remaining:
                break
            skip = self._precheck(engine)
            if skip:
                reasons.append(f"{engine}: {skip}")
                continue
            quota_key = self._QUOTA_KEYS[engine]
            runnable: list[dict[str, Any]] = []
            if quota_guard is None:
                runnable = remaining
                remaining = []
            else:
                next_remaining: list[dict[str, Any]] = []
                for it in remaining:
                    if quota_guard.try_reserve(quota_key):
                        runnable.append(it)
                    else:
                        next_remaining.append(it)
                remaining = next_remaining
                if not runnable:
                    reasons.append(f"{engine}: đã hết hạn mức tháng")
                    continue

            analyzer = (
                get_analyzer(engine)
                if self.industry == "raincoat"
                else get_analyzer(engine, industry=self.industry)
            )
            if not hasattr(analyzer, "analyze_batch"):
                failed_single: list[dict[str, Any]] = []
                for it in runnable:
                    rid = str(it["review_id"])
                    try:
                        if engine == self.OLLAMA:
                            with self._ollama_gate:
                                single_res = analyzer.analyze_review(it["text_raw"])
                        else:
                            single_res = analyzer.analyze_review(it["text_raw"])
                        llm_calls += 1
                    except Exception as exc:
                        logger.warning("Auto mode single fallback %s raised %s", engine, exc)
                        self._trip(engine)
                        if quota_guard is not None:
                            quota_guard.release(quota_key)
                        failed_single.append(it)
                        continue
                    if getattr(analyzer, "last_used_fallback", False):
                        self._trip(engine)
                        if quota_guard is not None:
                            quota_guard.release(quota_key)
                        failed_single.append(it)
                        continue
                    results[rid] = single_res
                    intent_by_rid[rid] = "review"
                    method_by_rid[rid] = engine
                    llm_batch_count += 1
                if failed_single:
                    reasons.append(f"{engine}: lỗi/hết hạn mức")
                    remaining = failed_single + remaining
                continue

            try:
                sub_res, sub_stats = analyzer.analyze_batch(
                    runnable,
                    batch_size=min(batch_size, 8 if engine == self.OLLAMA else 12),
                    shop_type=shop_type,
                    enable_hybrid_routing=False,
                )
            except Exception as exc:
                logger.warning("Auto mode batch %s raised %s", engine, exc)
                self._trip(engine)
                if quota_guard is not None:
                    for _ in runnable:
                        quota_guard.release(quota_key)
                reasons.append(f"{engine}: lỗi {type(exc).__name__}")
                remaining = runnable + remaining
                continue

            cache_hit_count += int(sub_stats.get("cache_hit_count", 0))
            llm_calls += int(sub_stats.get("llm_calls", 0))
            sub_methods = sub_stats.get("method_by_rid", {})
            sub_intents = sub_stats.get("intent_by_rid", {})

            failed_items: list[dict[str, Any]] = []
            for it in runnable:
                rid = str(it["review_id"])
                m_used = str(sub_methods.get(rid, ""))
                if "+b1_fallback" in m_used or m_used == self.RULE or rid not in sub_res:
                    if quota_guard is not None:
                        quota_guard.release(quota_key)
                    failed_items.append(it)
                else:
                    results[rid] = sub_res[rid]
                    intent_by_rid[rid] = str(sub_intents.get(rid) or "review")
                    method_by_rid[rid] = engine
            llm_batch_count += int(sub_stats.get("llm_batch_count", 0))

            if failed_items:
                self._trip(engine)
                reasons.append(f"{engine}: lỗi/hết hạn mức")
                remaining = failed_items + remaining

        for it in remaining:
            rid = str(it["review_id"])
            results[rid] = it["_b1_res"]
            intent_by_rid[rid] = "review"
            method_by_rid[rid] = self.RULE
            fallback_count += 1

        total_n = len(items)
        est_saved_pct = (
            round(max(0.0, min(99.0, (1.0 - (llm_calls / total_n)) * 100.0)), 1)
            if total_n > 0
            else 0.0
        )
        return results, {
            "cache_hit_count": cache_hit_count,
            "fast_path_rule_count": fast_path_rule_count,
            "llm_batch_count": llm_batch_count,
            "llm_calls": llm_calls,
            "fallback_count": fallback_count,
            "saved_single_calls": max(0, total_n - llm_calls),
            "fast_or_cached_count": cache_hit_count + fast_path_rule_count,
            "estimated_tokens_saved_pct": est_saved_pct,
            "intent_by_rid": intent_by_rid,
            "method_by_rid": method_by_rid,
            "switch_reasons": reasons[:6],
        }


@lru_cache(maxsize=32)
def get_analyzer(method: str = "a1_gemini_v2", industry: str | None = None) -> Any:
    """Instantiate and return cached analyzer according to method name and industry.

    Args:
        method: One of ('auto', 'b1_rule', 'a1_gemini_v2', 'a1_ollama').
        industry: Optional shop industry slug ('raincoat', 'fnb', 'services', ...).

    Returns:
        Analyzer instance with analyze_review(text: str) -> ReviewAnalysis interface.

    Raises:
        ValueError: If method is not supported.
    """
    m = method.strip().lower()
    eff_ind = normalize_industry(industry) if industry else "raincoat"
    if m == "auto":
        return AutoAnalyzer(industry=eff_ind)

    if m == "b1_rule":
        return B1RuleAnalyzer(enable_norm=True, industry=eff_ind)

    if m in ("a1_gemini_v2", "gemini_v2", "gemini"):
        return A1GeminiAnalyzer(
            prompt_path=_DEFAULT_PROMPT_PATH,
            prompt_version="v2",
            enable_norm=True,
            industry=eff_ind,
        )

    if m in ("a1_ollama", "ollama", "ollama_qwen"):
        return OllamaABSAAnalyzer(
            enable_norm=True,
            industry=eff_ind,
        )

    raise ValueError(f"Unsupported analyzer_method '{method}'. Choose from {SUPPORTED_METHODS}")


# CreBy: MenBoyBMN
