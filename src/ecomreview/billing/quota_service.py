"""Workspace technical capacity limits, AI engine inspection, and usage metering."""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any

from ecomreview.db.database import DatabaseManager
from ecomreview.llm_provider import (
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_OLLAMA_NUM_CTX,
    check_ollama_health,
    is_agent_llm_enabled,
    resolve_gemini_pool,
)

logger = logging.getLogger(__name__)


def _resolve_int_env(var_name: str, default: int, low: int = 1, high: int = 1000) -> int:
    raw = os.getenv(var_name, "").strip()
    if raw.isdigit():
        return max(low, min(high, int(raw)))
    return default


def current_month_key(now_utc: datetime | None = None) -> str:
    """Return canonical UTC YYYY-MM usage tracking month key."""
    dt = now_utc or datetime.now(timezone.utc)
    return dt.strftime("%Y-%m")


def get_workspace_capacity_limits() -> dict[str, Any]:
    """Return technical resource guardrails for a single user workspace."""
    from ecomreview.ingest_service import (
        DEFAULT_ANALYSIS_WORKERS,
        DEFAULT_DB_BATCH_SIZE,
        DEFAULT_OLLAMA_ANALYSIS_WORKERS,
        MAX_ASYNC_UPLOAD_ROWS,
        MAX_UPLOAD_FILE_BYTES,
        MAX_UPLOAD_ROWS,
    )

    return {
        "max_upload_file_mb": round(MAX_UPLOAD_FILE_BYTES / (1024 * 1024), 1),
        "max_upload_file_bytes": MAX_UPLOAD_FILE_BYTES,
        "max_sync_upload_rows": MAX_UPLOAD_ROWS,
        "max_async_upload_rows": MAX_ASYNC_UPLOAD_ROWS,
        "max_review_chars": 1500,
        "analysis_workers": _resolve_int_env(
            "ECOMREVIEW_ANALYSIS_WORKERS", DEFAULT_ANALYSIS_WORKERS, 1, 32
        ),
        "ollama_analysis_workers": _resolve_int_env(
            "OLLAMA_ANALYSIS_WORKERS", DEFAULT_OLLAMA_ANALYSIS_WORKERS, 1, 4
        ),
        "db_batch_size": _resolve_int_env(
            "ECOMREVIEW_DB_BATCH_SIZE", DEFAULT_DB_BATCH_SIZE, 10, 1000
        ),
        "max_jobs_per_minute": _resolve_int_env("ECOMREVIEW_TENANT_MAX_JOBS_PER_MIN", 15, 1, 1000),
        "upload_json_rate_limit_per_min": 30,
        "upload_file_rate_limit_per_min": 20,
        "max_shops_per_workspace": _resolve_int_env("ECOMREVIEW_MAX_SHOPS_PER_USER", 50, 1, 500),
        "max_users_per_workspace": _resolve_int_env(
            "ECOMREVIEW_MAX_USERS_PER_WORKSPACE", 50, 1, 500
        ),
    }


def get_ai_engine_capacity() -> dict[str, Any]:
    """Return active AI model engine configuration and fallback readiness."""
    engine = os.getenv("ECOMREVIEW_LLM_ENGINE", "gemini").strip().lower()
    if engine not in {"gemini", "ollama"}:
        engine = "gemini"

    active_gemini_model, gemini_pool = resolve_gemini_pool()
    gemini_key_configured = bool(os.getenv("GEMINI_API_KEY", "").strip())
    ollama_model = os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip() or DEFAULT_OLLAMA_MODEL
    ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    ollama_num_ctx = _resolve_int_env("OLLAMA_NUM_CTX", DEFAULT_OLLAMA_NUM_CTX, 1024, 32768)
    ollama_think = os.getenv("OLLAMA_THINK", "false").strip().lower() == "true"
    demo_cache_mode = os.getenv("DEMO_CACHE_MODE", "true").strip().lower() == "true"

    if engine == "ollama":
        ollama_health = check_ollama_health(base_url=ollama_base_url, timeout_sec=0.5)
        installed_models = ollama_health.get("models") or []
        model_installed = any(
            m == ollama_model or m == f"{ollama_model}:latest" for m in installed_models
        )
        engine_ready = bool(ollama_health.get("online")) and model_installed
        active_model = ollama_model
        model_pool = installed_models or [ollama_model]
        fallback_strategy = (
            "Tắt think mode & giới hạn num_ctx để chạy gọn trong 4GB VRAM, "
            "tự sửa JSON tối đa 2 lần; nếu Ollama ngoại tuyến sẽ tự chuyển sang B1RuleAnalyzer."
        )
    else:
        engine_ready = gemini_key_configured
        active_model = active_gemini_model
        model_pool = gemini_pool
        fallback_strategy = (
            "Tự động xoay vòng qua Gemini Model Pool khi gặp giới hạn RPM/TPM từ Google; "
            "nếu hết hạn mức hoặc mất kết nối sẽ tự chuyển sang B1RuleAnalyzer."
        )

    return {
        "engine": engine,
        "engine_label": "Ollama Local" if engine == "ollama" else "Google Gemini Cloud",
        "active_model": active_model,
        "model_pool": model_pool,
        "engine_ready": engine_ready,
        "gemini_key_configured": gemini_key_configured,
        "ollama_model": ollama_model,
        "ollama_base_url": ollama_base_url if engine == "ollama" else None,
        "ollama_num_ctx": ollama_num_ctx if engine == "ollama" else None,
        "ollama_think": ollama_think if engine == "ollama" else None,
        "demo_cache_mode": demo_cache_mode,
        "agent_llm_enabled": is_agent_llm_enabled(),
        "fallback_analyzer": "b1_rule",
        "fallback_strategy": fallback_strategy,
    }


def record_batch_usage(
    db: DatabaseManager,
    scenario_tag: str,
    *,
    llm_count: int = 0,
    rule_count: int = 0,
    gemini_count: int = 0,
    ollama_count: int = 0,
    month_key: str | None = None,
) -> dict[str, Any] | None:
    """Persist review ingestion usage safely without crashing callers if tables lag."""
    if llm_count <= 0 and rule_count <= 0 and gemini_count <= 0 and ollama_count <= 0:
        return None
    try:
        return db.increment_monthly_usage(
            scenario_tag=scenario_tag,
            month_key=month_key or current_month_key(),
            llm_reviews=max(0, int(llm_count)),
            rule_reviews=max(0, int(rule_count)),
            gemini_reviews=max(0, int(gemini_count)),
            ollama_reviews=max(0, int(ollama_count)),
        )
    except Exception as exc:
        logger.debug("Skipping monthly usage increment for %s: %s", scenario_tag, exc)
        return None


# --- Per-engine monthly quota (Gemini cloud / Ollama local) ---------------------------------

ENGINE_LABELS: dict[str, str] = {"gemini": "AI Gemini Flash", "ollama": "AI Local Ollama"}
_ENGINE_QUOTA_ENV: dict[str, tuple[str, int]] = {
    "gemini": ("GEMINI_MONTHLY_REVIEW_QUOTA", 1000),
    "ollama": ("OLLAMA_MONTHLY_REVIEW_QUOTA", 5000),
}


class EngineQuotaExceeded(Exception):
    """Raised when an AI engine has no monthly review quota left for the workspace."""


def engine_key_for_method(method: str) -> str | None:
    """Map an analyzer_method name to its quota engine key ('gemini' / 'ollama' / None)."""
    m = (method or "").strip().lower()
    if m in ("a1_gemini_v2", "gemini_v2", "gemini"):
        return "gemini"
    if m in ("a1_ollama", "ollama", "ollama_qwen"):
        return "ollama"
    return None


def get_engine_monthly_quotas() -> dict[str, int]:
    """Return monthly review quota per AI engine (0 means unlimited)."""
    quotas: dict[str, int] = {}
    for key, (env_name, default) in _ENGINE_QUOTA_ENV.items():
        raw = os.getenv(env_name, "").strip()
        quotas[key] = max(0, int(raw)) if raw.isdigit() else default
    return quotas


def resolve_workspace_shops(db: DatabaseManager, scenario_tag: str) -> list[str]:
    """Return every shop sharing a workspace (same Owner) with ``scenario_tag``."""
    shops = {scenario_tag}
    try:
        users = db.list_users()
    except Exception as exc:
        logger.debug("Workspace lookup failed for %s: %s", scenario_tag, exc)
        users = []
    for user in users:
        if str(user.get("role", "")).lower() != "owner":
            continue
        allowed = {str(s) for s in (user.get("allowed_shops") or [])}
        if scenario_tag in allowed:
            shops |= {s for s in allowed if s != "*"}
    return sorted(shops)


def get_engine_remaining(
    db: DatabaseManager, scenario_tag: str, month_key: str | None = None
) -> dict[str, int | None]:
    """Remaining monthly reviews per engine for the workspace (None = unlimited)."""
    quotas = get_engine_monthly_quotas()
    used = {"gemini": 0, "ollama": 0}
    try:
        usage = db.get_monthly_usage(
            resolve_workspace_shops(db, scenario_tag), month_key or current_month_key()
        )
        used["gemini"] = int(usage.get("gemini_reviews_used", 0))
        used["ollama"] = int(usage.get("ollama_reviews_used", 0))
    except Exception as exc:
        logger.debug("Engine usage lookup failed for %s: %s", scenario_tag, exc)
    return {key: (None if quotas[key] <= 0 else max(0, quotas[key] - used[key])) for key in quotas}


class EngineQuotaGuard:
    """Thread-safe per-batch reservation of remaining engine quota (used by Auto mode)."""

    def __init__(self, remaining: dict[str, int | None]):
        self._remaining = dict(remaining)
        self._lock = threading.Lock()

    def try_reserve(self, key: str) -> bool:
        with self._lock:
            left = self._remaining.get(key)
            if left is None:
                return True
            if left <= 0:
                return False
            self._remaining[key] = left - 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            left = self._remaining.get(key)
            if left is not None:
                self._remaining[key] = left + 1


def build_quota_guard(
    db: DatabaseManager, scenario_tag: str, month_key: str | None = None
) -> EngineQuotaGuard:
    return EngineQuotaGuard(get_engine_remaining(db, scenario_tag, month_key))


def assert_method_quota(
    db: DatabaseManager, scenario_tag: str, method: str, needed: int = 1
) -> None:
    """Block an explicitly chosen AI engine once its monthly quota is exhausted."""
    key = engine_key_for_method(method)
    if key is None:
        return
    remaining = get_engine_remaining(db, scenario_tag)[key]
    if remaining is None:
        return
    label = ENGINE_LABELS[key]
    quota = get_engine_monthly_quotas()[key]
    if remaining <= 0:
        raise EngineQuotaExceeded(
            f"{label} đã hết hạn mức tháng này ({quota:,} đánh giá) nên các tác vụ dùng model "
            "này đã ngưng. Hãy chọn chế độ Tự động hoặc phương thức khác, hoặc chờ sang tháng mới."
        )
    if needed > remaining:
        raise EngineQuotaExceeded(
            f"{label} chỉ còn {remaining:,} lượt trong tháng này, "
            f"không đủ cho {needed:,} đánh giá. "
            "Hãy giảm số lượng, chọn chế độ Tự động hoặc phương thức khác."
        )


def build_engine_status(
    usage: dict[str, Any], *, system_scope: bool = False
) -> list[dict[str, Any]]:
    """Describe Gemini cloud and Ollama local engines with monthly usage vs quota."""
    quotas = get_engine_monthly_quotas()
    primary = os.getenv("ECOMREVIEW_LLM_ENGINE", "gemini").strip().lower()
    gem_model, gem_pool = resolve_gemini_pool()
    gem_ready = bool(os.getenv("GEMINI_API_KEY", "").strip())
    oll_model = os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip() or DEFAULT_OLLAMA_MODEL
    health = check_ollama_health(timeout_sec=0.5)
    installed = health.get("models") or []
    oll_installed = any(m == oll_model or m == f"{oll_model}:latest" for m in installed)

    if not gem_ready:
        gem_note = "Chưa cấu hình GEMINI_API_KEY"
    else:
        gem_note = "Sẵn sàng"
    if not health.get("online"):
        oll_note = "Ollama chưa chạy trên máy"
    elif not oll_installed:
        oll_note = f"Chưa cài model {oll_model} (ollama pull {oll_model})"
    else:
        oll_note = "Sẵn sàng"

    specs = [
        ("gemini", "Google Gemini Cloud", "cloud", gem_model, gem_pool, gem_ready, gem_note),
        (
            "ollama",
            "Ollama Local",
            "local",
            oll_model,
            installed or [oll_model],
            bool(health.get("online")) and oll_installed,
            oll_note,
        ),
    ]
    engines: list[dict[str, Any]] = []
    for key, label, kind, model, pool, ready, note in specs:
        used = int(usage.get(f"{key}_reviews_used", 0))
        quota = quotas[key]
        unlimited = quota <= 0
        show_remaining = not unlimited and not system_scope
        remaining = max(0, quota - used) if show_remaining else None
        engines.append(
            {
                "key": key,
                "label": label,
                "kind": kind,
                "model": model,
                "model_pool": pool,
                "ready": ready,
                "status_note": note,
                "is_primary": primary == key,
                "monthly_quota": None if unlimited else quota,
                "used": used,
                "remaining": remaining,
                "percent_used": (
                    round(min(100.0, used * 100.0 / quota), 1) if show_remaining else None
                ),
                "exhausted": bool(show_remaining and used >= quota),
            }
        )
    return engines


def record_reply_usage(
    db: DatabaseManager,
    scenario_tag: str,
    count: int = 1,
    month_key: str | None = None,
) -> dict[str, Any] | None:
    """Increment monthly CSKH reply draft counter safely."""
    if count <= 0:
        return None
    try:
        return db.increment_monthly_usage(
            scenario_tag=scenario_tag,
            month_key=month_key or current_month_key(),
            replies_generated=int(count),
        )
    except Exception as exc:
        logger.debug("Skipping reply usage increment for %s: %s", scenario_tag, exc)
        return None


# CreBy: MenBoyBMN
