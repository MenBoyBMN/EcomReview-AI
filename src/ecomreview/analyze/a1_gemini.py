"""Proposed ABSA Analyzer (A1 v1): Gemini Flash with Structured Output & SHA-256 Cache.

Features:
- Prompt injection defense using XML encapsulation (`wrap_untrusted_review`).
- Few-shot guided ABSA extraction adhering to domain taxonomy.
- On-disk SHA-256 caching for instant zero-cost offline reproduction.
- Exponential backoff retry mechanism (1s, 2s, 4s) for rate limits (429/503).
- Post-validation of verbatim evidence fidelity against raw text.
"""

import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import errors

from ecomreview.agent.playbook_loader import build_industry_analyzer_prompt, normalize_industry
from ecomreview.analyze.ai_resilience import (
    RedisConcurrencyGate,
    RedisSharedCircuitBreaker,
    RedisTokenBucketLimiter,
)
from ecomreview.analyze.cache_store import ABSAAnalysisCache, build_normalized_cache_key
from ecomreview.analyze.hybrid_router import should_use_rule_fast_path
from ecomreview.llm_provider import DEFAULT_GEMINI_MODEL, resolve_gemini_pool
from ecomreview.normalize import normalize_social_text
from ecomreview.schemas import BatchReviewAnalysis, Polarity, ReviewAnalysis
from ecomreview.security import wrap_untrusted_review

load_dotenv()
logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _resolve_repo_path(path_val: str | Path) -> Path:
    p = Path(path_val)
    return p if p.is_absolute() else _PROJECT_ROOT / p


def post_validate_evidence(
    analysis: ReviewAnalysis, raw_text: str, norm_text: str
) -> ReviewAnalysis:
    """Verify that extracted evidence strings are verbatim substrings of input."""
    valid_opinions = []
    raw_lower = raw_text.lower()
    norm_lower = norm_text.lower()
    for op in analysis.opinions:
        ev = op.evidence.strip().lower()
        if not ev:
            continue
        is_valid = ev in raw_lower or ev in norm_lower
        if not is_valid:
            logger.warning(
                "Falsified/hallucinated evidence detected: '%s' not in text.", op.evidence
            )
            op.evidence_ok = False
        else:
            op.evidence_ok = True
        valid_opinions.append(op)

    analysis.opinions = valid_opinions
    return analysis


class A1GeminiAnalyzer:
    """Gemini Flash ABSA Analyzer with caching and retry backoff."""

    def __init__(
        self,
        model_id: str = DEFAULT_GEMINI_MODEL,
        prompt_path: str | Path = "prompts/analyzer_v2_frozen.md",
        cache_dir: str | Path = "data/cache",
        enable_norm: bool = True,
        api_key: str | None = None,
        prompt_version: str = "v2",
        max_retries: int = 3,
        quota_cooldown_sec: float = 120.0,
        redis_client: Any = None,
        industry: str | None = None,
    ):
        effective_model, self.model_pool = resolve_gemini_pool(model_id)
        self.model_id = effective_model
        self.industry = normalize_industry(industry) if industry else "raincoat"
        self.prompt_path = _resolve_repo_path(prompt_path)
        self.cache_dir = _resolve_repo_path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_store = ABSAAnalysisCache(cache_dir=self.cache_dir, redis_client=redis_client)
        self.enable_norm = enable_norm
        self.prompt_version = prompt_version
        self.max_retries = max_retries
        self.quota_cooldown_sec = quota_cooldown_sec
        self.fallback_on_quota: bool = True
        self._state_lock = threading.Lock()
        self._tls = threading.local()
        self._quota_exhausted_until: float = 0.0
        self._exhausted_models: set[str] = set()
        self._model_cooldown_until: dict[str, float] = {}
        self._rule_analyzer = None
        self._concurrency_gate = RedisConcurrencyGate(resource="gemini", redis_client=redis_client)
        self._rpm_limiter = RedisTokenBucketLimiter(resource="gemini", redis_client=redis_client)
        self._circuit_breaker = RedisSharedCircuitBreaker(redis_client=redis_client)

        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self._client: genai.Client | None = None

        if self.industry != "raincoat" and Path(prompt_path) == Path(
            "prompts/analyzer_v2_frozen.md"
        ):
            self.system_prompt = build_industry_analyzer_prompt(self.industry, compact=False)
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

    @property
    def last_model_used(self) -> str:
        """Thread-local name of the model (or fallback) that produced the last result."""
        return str(getattr(self._tls, "last_model_used", ""))

    @last_model_used.setter
    def last_model_used(self, value: str) -> None:
        self._tls.last_model_used = str(value or "")

    @property
    def quota_exhausted(self) -> bool:
        """Return True while the global quota circuit-breaker cooldown is active."""
        with self._state_lock:
            return time.monotonic() < self._quota_exhausted_until

    @quota_exhausted.setter
    def quota_exhausted(self, value: bool) -> None:
        with self._state_lock:
            self._quota_exhausted_until = (
                time.monotonic() + self.quota_cooldown_sec if value else 0.0
            )

    @property
    def client(self) -> genai.Client:
        """Lazy thread-safe initialization of Google GenAI client."""
        with self._state_lock:
            if self._client is None:
                if not self.api_key:
                    raise ValueError(
                        "GEMINI_API_KEY is not configured in environment or constructor."
                    )
                self._client = genai.Client(api_key=self.api_key, http_options={"timeout": 15000})
            return self._client

    def _compute_cache_key(self, text: str) -> str:
        """Generate normalized deterministic SHA-256 hash key for Redis/disk caching."""
        return build_normalized_cache_key(
            self.industry,
            self.prompt_version,
            text,
            enable_norm=self.enable_norm,
        )

    def _post_validate_evidence(
        self, analysis: ReviewAnalysis, raw_text: str, norm_text: str
    ) -> ReviewAnalysis:
        """Verify that extracted evidence strings are verbatim substrings of input."""
        return post_validate_evidence(analysis, raw_text, norm_text)

    def _fallback_b1(self, text: str, norm_text: str) -> ReviewAnalysis:
        """Run deterministic B1 rule fallback respecting `self.enable_norm`."""
        from ecomreview.analyze.b1_rule import B1RuleAnalyzer

        self.last_used_fallback = True
        self.last_model_used = "b1_rule"
        with self._state_lock:
            if self._rule_analyzer is None:
                self._rule_analyzer = B1RuleAnalyzer(
                    enable_norm=self.enable_norm, industry=self.industry
                )
            rule_analyzer = self._rule_analyzer
        fallback_res = rule_analyzer.analyze_review(text)
        return self._post_validate_evidence(fallback_res, text, norm_text)

    def analyze_review(self, text: str) -> ReviewAnalysis:
        """Analyze a single customer review with caching and backoff."""
        self.last_used_fallback = False
        self.last_model_used = ""
        if not text or not text.strip():
            return ReviewAnalysis(
                overall_sentiment=Polarity.NEU,
                opinions=[],
                informative=False,
            )

        norm_text = normalize_social_text(text, enable=self.enable_norm)
        cache_key = self._compute_cache_key(text)

        # 1. Check shared Redis + local SHA-256 cache
        candidate_keys = [cache_key]
        clean = text.strip()
        if self.industry == "raincoat":
            if norm_text.strip() == clean:
                alt_k1 = hashlib.sha256(
                    f"{self.model_id}|{self.prompt_version}|True|{clean}".encode("utf-8")
                ).hexdigest()
                alt_k2 = hashlib.sha256(
                    f"{self.model_id}|v1|True|{clean}".encode("utf-8")
                ).hexdigest()
                candidate_keys.extend([alt_k1, alt_k2])
            elif self.enable_norm:
                alt_v1 = hashlib.sha256(
                    f"{self.model_id}|v1|True|{clean}".encode("utf-8")
                ).hexdigest()
                candidate_keys.append(alt_v1)

        for ck in dict.fromkeys(candidate_keys):
            cached_data = self.cache_store.get(ck)
            if cached_data is not None:
                try:
                    analysis = ReviewAnalysis.model_validate(cached_data)
                    if ck != cache_key:
                        self.cache_store.set(cache_key, analysis.model_dump(mode="json"))
                    self.last_model_used = self.model_id
                    return self._post_validate_evidence(analysis, text, norm_text)
                except Exception as e:
                    logger.warning("Cache validation failed for key %s: %s.", ck, e)

        # Fast circuit-breaker if ALL models in pool are in cooldown or API key is not configured
        if (self.quota_exhausted or not self.api_key) and self.fallback_on_quota:
            if not self.api_key:
                self.quota_exhausted = True
            return self._fallback_b1(text, norm_text)

        # 2. Prepare prompt with security encapsulation
        wrapped_content = wrap_untrusted_review(norm_text if self.enable_norm else text)
        full_prompt = (
            f"{self.system_prompt}\n\n"
            f"Vui lòng phân tích đánh giá sau và trả về định dạng JSON hợp lệ:\n"
            f"{wrapped_content}"
        )

        # 3. Call Gemini API strictly in priority order (primary model first, fallback on failure)
        delays = [1.0, 2.0, 4.0]
        response_text = ""
        used_model = ""
        last_error: Exception | None = None
        now_mono = time.monotonic()

        with self._state_lock:
            active_pool = [
                m
                for m in self.model_pool
                if m not in self._exhausted_models
                and self._model_cooldown_until.get(m, 0.0) <= now_mono
                and not self._circuit_breaker.is_open(m)
            ]
            if not active_pool:
                active_pool = [m for m in self.model_pool if m not in self._exhausted_models]
            if not active_pool:
                active_pool = list(self.model_pool)

        for model_cand in active_pool:
            for attempt in range(min(self.max_retries, len(delays))):
                try:
                    self._rpm_limiter.wait_for_slot(max_wait_sec=5.0)
                    with self._concurrency_gate.acquire():
                        response = self.client.models.generate_content(
                            model=model_cand,
                            contents=full_prompt,
                            config={
                                "response_mime_type": "application/json",
                                "response_schema": ReviewAnalysis,
                                "temperature": 0.0,
                            },
                        )
                    if response and response.text:
                        response_text = response.text
                        used_model = model_cand
                        break
                except (errors.APIError, errors.ServerError, errors.ClientError) as e:
                    last_error = e
                    err_str = str(e)
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        with self._state_lock:
                            self._exhausted_models.add(model_cand)
                        break
                    if (
                        "RESOURCE_EXHAUSTED" in err_str
                        or "Quota exceeded" in err_str
                        or "429" in err_str
                        or "503" in err_str
                        or "UNAVAILABLE" in err_str
                        or "504" in err_str
                        or "DEADLINE_EXCEEDED" in err_str
                    ):
                        logger.warning(
                            "Rate/quota/overload error on model %s (%s). "
                            "Cooling down 60s and switching model...",
                            model_cand,
                            err_str[:80],
                        )
                        with self._state_lock:
                            self._model_cooldown_until[model_cand] = time.monotonic() + 60.0
                        self._circuit_breaker.trip(model_cand, cooldown_sec=60.0)
                        break
                    wait_time = delays[attempt]
                    logger.warning(
                        "Model %s error (attempt %d): %s. Backing off %.1fs...",
                        model_cand,
                        attempt + 1,
                        e,
                        wait_time,
                    )
                    time.sleep(wait_time)
                except Exception as e:
                    last_error = e
                    time.sleep(delays[attempt])

            if response_text:
                break

        if not response_text:
            self.quota_exhausted = True
            if self.fallback_on_quota:
                logger.warning(
                    "All Gemini models in pool failed/exhausted. Using offline fallback for '%s'.",
                    text[:40],
                )
                return self._fallback_b1(text, norm_text)

            raise RuntimeError(
                f"Failed to obtain response from Gemini API after retries: {last_error}"
            )

        # 4. Parse into Pydantic ReviewAnalysis with fallback guard
        try:
            raw_json = json.loads(response_text)
            analysis = ReviewAnalysis.model_validate(raw_json)
        except Exception as exc:
            if self.fallback_on_quota:
                logger.warning("Failed to parse Gemini JSON output (%s). Falling back to B1.", exc)
                return self._fallback_b1(text, norm_text)
            raise RuntimeError(f"Invalid Gemini JSON response: {exc}") from exc

        self.last_model_used = used_model
        # 5. Persist genuine primary-model response to shared Redis + disk cache
        if used_model == self.model_id:
            self.cache_store.set(cache_key, analysis.model_dump(mode="json"))

        # 6. Post-validate evidence fidelity
        return self._post_validate_evidence(analysis, text, norm_text)

    def _call_gemini_batch_chunk(
        self, chunk: list[dict[str, Any]]
    ) -> tuple[dict[str, tuple[ReviewAnalysis, str]], str]:
        """Send 10-15 reviews in one Gemini call; return {rid: (ReviewAnalysis, intent)}."""
        if not chunk:
            return {}, ""
        review_blocks = []
        for item in chunk:
            rid = str(item["review_id"])
            norm_t = str(item["norm_text"])
            wrapped = wrap_untrusted_review(norm_t if self.enable_norm else str(item["text_raw"]))
            review_blocks.append(f'<review_item id="{rid}">\n{wrapped}\n</review_item>')

        prompt = (
            f"{self.system_prompt}\n\n"
            f"Hãy phân tích ĐỒNG THỜI {len(chunk)} phản hồi sau đây. "
            "Trả về JSON theo schema BatchReviewAnalysis, giữ nguyên chính xác từng `review_id` "
            "và điền `intent_type` ('review'|'lead'|'complaint'|'spam').\n\n"
            + "\n".join(review_blocks)
        )

        now_mono = time.monotonic()
        with self._state_lock:
            active_pool = [
                m
                for m in self.model_pool
                if m not in self._exhausted_models
                and self._model_cooldown_until.get(m, 0.0) <= now_mono
                and not self._circuit_breaker.is_open(m)
            ]
            if not active_pool:
                active_pool = [m for m in self.model_pool if m not in self._exhausted_models]
            if not active_pool:
                active_pool = list(self.model_pool)

        response_text = ""
        used_model = ""
        for model_cand in active_pool:
            for attempt in range(min(2, self.max_retries)):
                try:
                    self._rpm_limiter.wait_for_slot(max_wait_sec=5.0)
                    with self._concurrency_gate.acquire():
                        response = self.client.models.generate_content(
                            model=model_cand,
                            contents=prompt,
                            config={
                                "response_mime_type": "application/json",
                                "response_schema": BatchReviewAnalysis,
                                "temperature": 0.0,
                            },
                        )
                    if response and response.text:
                        response_text = response.text
                        used_model = model_cand
                        break
                except (errors.APIError, errors.ServerError, errors.ClientError) as e:
                    err_str = str(e)
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        with self._state_lock:
                            self._exhausted_models.add(model_cand)
                        break
                    if any(
                        tok in err_str
                        for tok in (
                            "RESOURCE_EXHAUSTED",
                            "Quota exceeded",
                            "429",
                            "503",
                            "504",
                            "UNAVAILABLE",
                        )
                    ):
                        with self._state_lock:
                            self._model_cooldown_until[model_cand] = time.monotonic() + 60.0
                        self._circuit_breaker.trip(model_cand, cooldown_sec=60.0)
                        break
                    time.sleep(1.0 * (attempt + 1))
                except Exception:
                    time.sleep(0.5)
            if response_text:
                break

        if not response_text:
            return {}, ""

        try:
            batch_obj = BatchReviewAnalysis.model_validate(json.loads(response_text))
        except Exception as exc:
            logger.warning("Batch JSON parse failed (%s); splitting/falling back.", exc)
            return {}, ""

        parsed: dict[str, tuple[ReviewAnalysis, str]] = {}
        item_lookup = {str(it["review_id"]): it for it in chunk}
        for res_item in batch_obj.items:
            rid = str(res_item.review_id).strip()
            src = item_lookup.get(rid)
            if not src:
                continue
            ra = ReviewAnalysis(
                overall_sentiment=res_item.overall_sentiment,
                opinions=res_item.opinions,
                informative=res_item.informative,
            )
            validated = self._post_validate_evidence(
                ra, str(src["text_raw"]), str(src["norm_text"])
            )
            intent_val = str(res_item.intent_type or "review").strip().lower()
            if intent_val not in {"review", "lead", "complaint", "spam"}:
                intent_val = "review"
            parsed[rid] = (validated, intent_val)
        return parsed, used_model

    def analyze_batch(
        self,
        items: list[dict[str, Any]],
        *,
        batch_size: int = 12,
        shop_type: str | None = None,
        enable_hybrid_routing: bool = True,
    ) -> tuple[dict[str, ReviewAnalysis], dict[str, Any]]:
        """Analyze a list of {review_id, text_raw, rating} dicts with 4-layer optimization."""
        eff_batch = max(1, min(15, int(batch_size)))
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
                "estimated_tokens_saved_pct": 0.0,
                "intent_by_rid": {},
                "method_by_rid": {},
            }

        # 1. Prepare normalized text + cache keys & batch lookup Redis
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
                    results[rid] = self._post_validate_evidence(ra, it["text_raw"], it["norm_text"])
                    intent_by_rid[rid] = str(c_payload.get("intent_type") or "review")
                    method_by_rid[rid] = self.model_id
                    cache_hit_count += 1
                    continue
                except Exception:
                    pass
            after_cache.append(it)

        # 2. Smart Hybrid Tiered Routing
        llm_needed: list[dict[str, Any]] = []
        for it in after_cache:
            rid = it["review_id"]
            b1_res = self._fallback_b1(it["text_raw"], it["norm_text"])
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

        # 3. Batch Inference (10-15 reviews / 1 request) with automatic split on error
        to_cache: dict[str, dict[str, Any]] = {}
        if llm_needed and not self.quota_exhausted and self.api_key:
            queue_chunks: list[list[dict[str, Any]]] = [
                llm_needed[i : i + eff_batch] for i in range(0, len(llm_needed), eff_batch)
            ]
            for chunk in queue_chunks:
                llm_calls += 1
                parsed, used_model = self._call_gemini_batch_chunk(chunk)
                missing = [it for it in chunk if it["review_id"] not in parsed]

                # Self-healing split if batch partially or fully failed
                if missing and len(chunk) > 2:
                    mid = len(missing) // 2
                    for sub in (missing[:mid], missing[mid:]):
                        if sub:
                            llm_calls += 1
                            sub_parsed, sub_model = self._call_gemini_batch_chunk(sub)
                            parsed.update(sub_parsed)
                            if sub_model and not used_model:
                                used_model = sub_model

                for it in chunk:
                    rid = it["review_id"]
                    if rid in parsed:
                        ra, intent_val = parsed[rid]
                        results[rid] = ra
                        intent_by_rid[rid] = intent_val
                        method_by_rid[rid] = used_model or self.model_id
                        llm_batch_count += 1
                        if used_model == self.model_id:
                            payload = ra.model_dump(mode="json")
                            payload["intent_type"] = intent_val
                            to_cache[it["cache_key"]] = payload
                    else:
                        results[rid] = it["_b1_res"]
                        intent_by_rid[rid] = "review"
                        method_by_rid[rid] = "a1_gemini_v2+b1_fallback"
                        fallback_count += 1
        elif llm_needed:
            if not self.api_key:
                self.quota_exhausted = True
            for it in llm_needed:
                rid = it["review_id"]
                results[rid] = it["_b1_res"]
                intent_by_rid[rid] = "review"
                method_by_rid[rid] = "a1_gemini_v2+b1_fallback"
                fallback_count += 1

        if to_cache:
            self.cache_store.mset_many(to_cache)

        total_n = len(items)
        saved_items = cache_hit_count + fast_path_rule_count
        # Batching also saves repeated system prompts (~80% system-prompt overhead on LLM items)
        est_saved_pct = 0.0
        if total_n > 0:
            effective_calls = llm_calls
            est_saved_pct = round(
                max(0.0, min(99.0, (1.0 - (effective_calls / total_n)) * 100.0)),
                1,
            )

        return results, {
            "cache_hit_count": cache_hit_count,
            "fast_path_rule_count": fast_path_rule_count,
            "llm_batch_count": llm_batch_count,
            "llm_calls": llm_calls,
            "fallback_count": fallback_count,
            "saved_single_calls": max(0, total_n - llm_calls),
            "fast_or_cached_count": saved_items,
            "estimated_tokens_saved_pct": est_saved_pct,
            "intent_by_rid": intent_by_rid,
            "method_by_rid": method_by_rid,
        }


# CreBy: MenBoyBMN
