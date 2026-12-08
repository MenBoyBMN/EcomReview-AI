"""Unified LLM Provider Layer supporting Cloud Gemini & Local Ollama (qwen3:4b).

Provides a plug-and-play abstraction (`UnifiedLLMClient`) with:
- `EngineMode.GEMINI_CLOUD`: Google GenAI SDK (`gemini-4-hydrogen` pool) with Structured Output.
- `EngineMode.OLLAMA_LOCAL`: Local Ollama (`qwen3:4b` via `/api/chat` with native JSON Schema),
  tuned for 4GB VRAM GPUs (`think=False`, bounded `num_ctx=2048`, `num_predict=384`, `keep_alive`).
- Self-Healing JSON Retry: Up to 2 automatic schema-repair retries when local output drifts.
- Thread-safe offline circuit-breaker + Deterministic Fallback (`B1RuleAnalyzer`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from enum import Enum
from typing import Any, Callable, TypeVar

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

from ecomreview.schemas import ReviewAnalysis

load_dotenv()
logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_POOL: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
)

DEFAULT_OLLAMA_MODEL = "qwen3:4b"
DEFAULT_OLLAMA_NUM_CTX = 2048
DEFAULT_OLLAMA_NUM_PREDICT = 384
DEFAULT_OLLAMA_TIMEOUT_SEC = 120.0
DEFAULT_OLLAMA_KEEP_ALIVE = "10m"
DEFAULT_OLLAMA_OFFLINE_COOLDOWN_SEC = 30.0


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name, "").strip()
    if raw.isdigit():
        return max(low, min(high, int(raw)))
    return default


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(low, min(high, float(raw)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if raw in {"true", "1", "yes"}:
        return True
    if raw in {"false", "0", "no"}:
        return False
    return default


def resolve_gemini_pool(default_model: str = DEFAULT_GEMINI_MODEL) -> tuple[str, list[str]]:
    """Resolve effective Gemini model ID and ordered fallback pool from environment."""
    effective_model = os.getenv("GEMINI_MODEL", default_model)
    env_pool = [m.strip() for m in os.getenv("GEMINI_MODEL_POOL", "").split(",") if m.strip()]
    pool = env_pool or [effective_model, *DEFAULT_GEMINI_POOL[1:]]
    return effective_model, list(dict.fromkeys(pool))


T = TypeVar("T", bound=BaseModel)


class EngineMode(str, Enum):
    """Supported AI Backend Engines for EcomReview AI."""

    GEMINI_CLOUD = "gemini"
    OLLAMA_LOCAL = "ollama"


def check_ollama_health(
    base_url: str | None = None,
    timeout_sec: float = 1.5,
) -> dict[str, Any]:
    """Check whether local Ollama service is reachable and list available models."""
    url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
    try:
        resp = requests.get(f"{url}/api/tags", timeout=timeout_sec)
        if resp.status_code == 200:
            data = resp.json() or {}
            models = [str(m.get("name", "")) for m in data.get("models", [])]
            return {"online": True, "base_url": url, "models": models}
    except Exception as exc:
        logger.debug("Ollama health check failed for %s: %s", url, exc)
    return {"online": False, "base_url": url, "models": []}


class UnifiedLLMClient:
    """Unified structured-output LLM client with Self-Healing Retry for Cloud & Local AI."""

    def __init__(
        self,
        mode: EngineMode | str = EngineMode.GEMINI_CLOUD,
        gemini_model: str = DEFAULT_GEMINI_MODEL,
        ollama_model: str = DEFAULT_OLLAMA_MODEL,
        ollama_base_url: str | None = None,
        api_key: str | None = None,
        max_self_heal_retries: int = 2,
        http_post_fn: Callable[..., Any] | None = None,
        ollama_num_ctx: int | None = None,
        ollama_num_predict: int | None = None,
        ollama_timeout_sec: float | None = None,
        ollama_keep_alive: str | None = None,
        ollama_think: bool | None = None,
        ollama_offline_cooldown_sec: float = DEFAULT_OLLAMA_OFFLINE_COOLDOWN_SEC,
    ):
        self.mode = mode if isinstance(mode, EngineMode) else EngineMode(str(mode).lower())
        self.gemini_model, self.gemini_model_pool = resolve_gemini_pool(gemini_model)
        self.ollama_model = os.getenv("OLLAMA_MODEL", ollama_model).strip() or ollama_model
        self.ollama_base_url = (
            ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        ).rstrip("/")
        self.ollama_num_ctx = (
            max(1024, min(32768, int(ollama_num_ctx)))
            if ollama_num_ctx is not None
            else _env_int("OLLAMA_NUM_CTX", DEFAULT_OLLAMA_NUM_CTX, 1024, 32768)
        )
        self.ollama_num_predict = (
            max(128, min(4096, int(ollama_num_predict)))
            if ollama_num_predict is not None
            else _env_int("OLLAMA_NUM_PREDICT", DEFAULT_OLLAMA_NUM_PREDICT, 128, 4096)
        )
        self.ollama_timeout_sec = (
            max(3.0, min(300.0, float(ollama_timeout_sec)))
            if ollama_timeout_sec is not None
            else _env_float("OLLAMA_TIMEOUT_SEC", DEFAULT_OLLAMA_TIMEOUT_SEC, 3.0, 300.0)
        )
        self.ollama_keep_alive = (
            ollama_keep_alive
            if ollama_keep_alive is not None
            else (os.getenv("OLLAMA_KEEP_ALIVE", DEFAULT_OLLAMA_KEEP_ALIVE).strip() or "10m")
        )
        self.ollama_think = (
            bool(ollama_think) if ollama_think is not None else _env_bool("OLLAMA_THINK", False)
        )
        self.ollama_offline_cooldown_sec = max(0.0, float(ollama_offline_cooldown_sec))
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.max_self_heal_retries = max_self_heal_retries
        self._http_post = http_post_fn or requests.post
        from ecomreview.analyze.b1_rule import B1RuleAnalyzer

        self._b1_fallback = B1RuleAnalyzer(enable_norm=True)
        self._tls = threading.local()
        self._state_lock = threading.Lock()
        self._ollama_offline_until: float = 0.0

    @property
    def last_used_fallback(self) -> bool:
        """Thread-local flag indicating whether the last call on this thread used B1 fallback."""
        return bool(getattr(self._tls, "last_used_fallback", False))

    @last_used_fallback.setter
    def last_used_fallback(self, value: bool) -> None:
        self._tls.last_used_fallback = bool(value)

    def _is_ollama_offline_cooled_down(self) -> bool:
        with self._state_lock:
            return time.monotonic() < self._ollama_offline_until

    def _trip_ollama_offline(self) -> None:
        if self.ollama_offline_cooldown_sec <= 0:
            return
        with self._state_lock:
            self._ollama_offline_until = time.monotonic() + self.ollama_offline_cooldown_sec

    def _clear_ollama_offline(self) -> None:
        with self._state_lock:
            self._ollama_offline_until = 0.0

    def generate_structured(
        self,
        prompt: str,
        schema_cls: type[T],
        system_instruction: str = "",
        raw_review_for_fallback: str = "",
    ) -> T:
        """Generate a validated Pydantic object from either Gemini Cloud or Ollama Local."""
        self.last_used_fallback = False
        if self.mode == EngineMode.OLLAMA_LOCAL:
            return self._call_ollama_with_self_healing(
                prompt=prompt,
                schema_cls=schema_cls,
                system_instruction=system_instruction,
                raw_review_for_fallback=raw_review_for_fallback,
            )
        return self._call_gemini_or_fallback(
            prompt=prompt,
            schema_cls=schema_cls,
            system_instruction=system_instruction,
            raw_review_for_fallback=raw_review_for_fallback,
        )

    def _call_ollama_with_self_healing(
        self,
        prompt: str,
        schema_cls: type[T],
        system_instruction: str = "",
        raw_review_for_fallback: str = "",
    ) -> T:
        """Call local Ollama `/api/chat` with JSON schema enforcement and self-healing retry."""
        if (
            self._is_ollama_offline_cooled_down()
            and schema_cls is ReviewAnalysis
            and raw_review_for_fallback
        ):
            self.last_used_fallback = True
            return self._b1_fallback.analyze_review(raw_review_for_fallback)  # type: ignore[return-value]

        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        json_schema = schema_cls.model_json_schema()
        last_error = ""
        explicit_think_env = bool(os.getenv("OLLAMA_THINK", "").strip())
        attach_think = self.ollama_model.lower().startswith("qwen3") or explicit_think_env

        is_batch_plan = schema_cls.__name__ == "ActionPlanBatch"
        eff_num_ctx = max(self.ollama_num_ctx, 4096) if is_batch_plan else self.ollama_num_ctx
        eff_num_predict = (
            max(self.ollama_num_predict, 1536) if is_batch_plan else self.ollama_num_predict
        )

        for attempt in range(self.max_self_heal_retries + 1):
            if attempt > 0 and last_error:
                heal_msg = (
                    f"JSON trước đó của bạn bị lỗi cấu trúc Pydantic: {last_error}. "
                    f"Hãy sửa lại và chỉ trả về JSON hợp lệ khớp chính xác với schema."
                )
                messages.append({"role": "user", "content": heal_msg})

            payload: dict[str, Any] = {
                "model": self.ollama_model,
                "messages": messages,
                "format": json_schema,
                "options": {
                    "temperature": 0.0,
                    "seed": 42,
                    "num_ctx": eff_num_ctx,
                    "num_predict": eff_num_predict,
                },
                "keep_alive": self.ollama_keep_alive,
                "stream": False,
            }
            if attach_think:
                payload["think"] = self.ollama_think

            raw_content = ""
            try:
                resp = self._http_post(
                    f"{self.ollama_base_url}/api/chat",
                    json=payload,
                    timeout=self.ollama_timeout_sec,
                )
                resp.raise_for_status()
                self._clear_ollama_offline()
                body = resp.json()
                raw_content = str(body.get("message", {}).get("content", "")).strip()
                return schema_cls.model_validate_json(raw_content)
            except (ValidationError, json.JSONDecodeError) as exc:
                if raw_content:
                    messages.append({"role": "assistant", "content": raw_content})
                if isinstance(exc, ValidationError):
                    last_error = str(exc.errors()[0].get("msg", str(exc)))
                else:
                    last_error = f"Invalid JSON syntax: {exc}"
                continue
            except (
                requests.exceptions.RequestException,
                ConnectionError,
                TimeoutError,
                OSError,
            ) as exc:
                last_error = str(exc)
                self._trip_ollama_offline()
                break
            except Exception as exc:
                last_error = str(exc)
                break

        if schema_cls is ReviewAnalysis and raw_review_for_fallback:
            self.last_used_fallback = True
            return self._b1_fallback.analyze_review(raw_review_for_fallback)  # type: ignore[return-value]
        raise RuntimeError(f"Ollama structured generation failed after retries: {last_error}")

    def _call_gemini_or_fallback(
        self,
        prompt: str,
        schema_cls: type[T],
        system_instruction: str = "",
        raw_review_for_fallback: str = "",
    ) -> T:
        """Call Google Gemini Flash with Structured Output or fallback safely when offline."""
        if self.api_key:
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=self.api_key, http_options={"timeout": 15000})
                full_prompt = f"{system_instruction}\n\n{prompt}".strip()
                for model_cand in self.gemini_model_pool:
                    try:
                        response = client.models.generate_content(
                            model=model_cand,
                            contents=full_prompt,
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                response_schema=schema_cls,
                                temperature=0.0,
                                seed=42,
                            ),
                        )
                        if response.text:
                            return schema_cls.model_validate_json(response.text)
                    except Exception as exc:
                        logger.warning(
                            "Gemini model %s failed in UnifiedLLMClient: %s", model_cand, exc
                        )
                        continue
            except Exception as exc:
                logger.warning("Gemini client setup failed in UnifiedLLMClient: %s", exc)

        if schema_cls is ReviewAnalysis and raw_review_for_fallback:
            self.last_used_fallback = True
            return self._b1_fallback.analyze_review(raw_review_for_fallback)  # type: ignore[return-value]

        if not self._is_ollama_offline_cooled_down():
            health = check_ollama_health(base_url=self.ollama_base_url, timeout_sec=0.8)
            installed = health.get("models")
            model_ok = installed is None or any(
                m == self.ollama_model or m == f"{self.ollama_model}:latest" for m in installed
            )
            if health.get("online") and model_ok:
                logger.warning(
                    "Gemini Cloud API unavailable for %s; falling back to local Ollama (%s).",
                    schema_cls.__name__,
                    self.ollama_model,
                )
                try:
                    return self._call_ollama_with_self_healing(
                        prompt=prompt,
                        schema_cls=schema_cls,
                        system_instruction=system_instruction,
                        raw_review_for_fallback=raw_review_for_fallback,
                    )
                except Exception as oll_exc:
                    logger.warning("Ollama fallback after Gemini failure also failed: %s", oll_exc)

        raise RuntimeError("Gemini Cloud API unavailable and no fallback review provided.")


def is_agent_llm_enabled() -> bool:
    """Return True only when agent LLM reasoning is explicitly enabled outside demo cache mode."""
    raw_flag = os.getenv("ECOMREVIEW_AGENT_LLM_ENABLED") or os.getenv(
        "ECOMREVIEW_AGENT_LLM", "false"
    )
    agent_flag = raw_flag.strip().lower() == "true"
    demo_mode = os.getenv("DEMO_CACHE_MODE", "true").strip().lower() == "true"
    return agent_flag and not demo_mode


def get_default_llm_client() -> UnifiedLLMClient:
    """Instantiate UnifiedLLMClient configured from ECOMREVIEW_LLM_ENGINE."""
    engine = os.getenv("ECOMREVIEW_LLM_ENGINE", "gemini").strip().lower()
    mode = EngineMode.OLLAMA_LOCAL if engine == "ollama" else EngineMode.GEMINI_CLOUD
    return UnifiedLLMClient(mode=mode)


# CreBy: MenBoyBMN
