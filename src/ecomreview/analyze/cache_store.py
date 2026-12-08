"""Shared Redis-first SHA-256 ABSA analysis cache store with normalized cache keys."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from ecomreview.api.metrics import metrics_registry

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL_SEC = 7 * 86400  # 7 days
_EDGE_NOISE_RE = re.compile(r"^[\s.,!?;:~\"'()\[\]]+|[\s.,!?;:~\"'()\[\]]+$")


def normalize_cache_text(text: str) -> str:
    """Normalize text for cache deduplication (lowercase, collapse spaces, trim edge noise)."""
    collapsed = " ".join((text or "").strip().lower().split())
    return _EDGE_NOISE_RE.sub("", collapsed).strip()


def build_normalized_cache_key(
    industry: str,
    prompt_version: str,
    text: str,
    *,
    enable_norm: bool = True,
) -> str:
    """Build deterministic SHA-256 key independent of model_id and shop slug."""
    norm = normalize_cache_text(text)
    ind = (industry or "raincoat").strip().lower() or "raincoat"
    pv = (prompt_version or "v2").strip().lower() or "v2"
    raw_key = f"{ind}|{pv}|{bool(enable_norm)}|{norm}"
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _resolve_ttl_seconds(ttl_sec: int | None) -> int:
    if ttl_sec is not None:
        return max(60, int(ttl_sec))
    raw = os.getenv("ECOMREVIEW_LLM_CACHE_TTL_SEC", "").strip()
    if raw.isdigit():
        return max(60, int(raw))
    return DEFAULT_CACHE_TTL_SEC


class ABSAAnalysisCache:
    """Redis-first SHA-256 analysis cache with optional disk fallback when Redis is absent."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        redis_client: Any = None,
        ttl_sec: int | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.ttl_sec = _resolve_ttl_seconds(ttl_sec)
        self._lock = threading.Lock()
        self._redis_client = redis_client
        self._redis_checked = redis_client is not None
        self.hits_redis = 0
        self.hits_disk = 0
        self.misses = 0

    def _get_redis(self) -> Any:
        if self._redis_checked:
            return self._redis_client
        with self._lock:
            if self._redis_checked:
                return self._redis_client
            self._redis_checked = True
            if os.getenv("ECOMREVIEW_REDIS_CACHE_DISABLE", "false").strip().lower() == "true":
                return None
            redis_url = os.getenv("REDIS_URL", "").strip()
            if not redis_url:
                return None
            try:
                import redis

                client = redis.Redis.from_url(
                    redis_url,
                    socket_connect_timeout=1,
                    socket_timeout=1,
                    decode_responses=True,
                )
                client.ping()
                self._redis_client = client
            except Exception as exc:
                logger.debug("Redis unavailable for ABSA cache, using disk fallback: %s", exc)
                self._redis_client = None
            return self._redis_client

    def get(self, cache_key: str) -> dict[str, Any] | None:
        """Fetch cached ABSA dict by SHA-256 key from Redis or fallback local disk."""
        r_client = self._get_redis()
        redis_key = f"ecomreview:absa:{cache_key}"
        if r_client is not None:
            try:
                raw = r_client.get(redis_key)
                if raw:
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8")
                    data = json.loads(raw)
                    with self._lock:
                        self.hits_redis += 1
                    metrics_registry.inc_cache_event("redis_hit")
                    return data
            except Exception as exc:
                logger.debug("Redis cache read failed for %s: %s", cache_key[:12], exc)

        if self.cache_dir is not None:
            cand_file = self.cache_dir / f"gemini_{cache_key}.json"
            if cand_file.exists():
                try:
                    data = json.loads(cand_file.read_text(encoding="utf-8"))
                    with self._lock:
                        self.hits_disk += 1
                    metrics_registry.inc_cache_event("disk_hit")
                    if r_client is not None:
                        try:
                            r_client.set(
                                redis_key,
                                json.dumps(data, ensure_ascii=False),
                                ex=self.ttl_sec,
                            )
                        except Exception:
                            pass
                    return data
                except Exception as exc:
                    logger.warning("Disk cache read failed for key %s: %s.", cache_key, exc)

        with self._lock:
            self.misses += 1
        metrics_registry.inc_cache_event("miss")
        return None

    def mget_many(self, cache_keys: list[str]) -> dict[str, dict[str, Any]]:
        """Batch-fetch cached ABSA dicts from Redis (mget) or fallback individual gets."""
        unique_keys = list(dict.fromkeys(k for k in cache_keys if k))
        if not unique_keys:
            return {}
        found: dict[str, dict[str, Any]] = {}
        r_client = self._get_redis()
        if r_client is not None and hasattr(r_client, "mget"):
            try:
                redis_keys = [f"ecomreview:absa:{k}" for k in unique_keys]
                raw_vals = r_client.mget(redis_keys)
                for ck, raw in zip(unique_keys, raw_vals):
                    if not raw:
                        continue
                    try:
                        txt = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                        found[ck] = json.loads(txt)
                        with self._lock:
                            self.hits_redis += 1
                        metrics_registry.inc_cache_event("redis_hit")
                    except Exception:
                        pass
                return found
            except Exception as exc:
                logger.debug("Redis mget failed, falling back to single gets: %s", exc)

        for ck in unique_keys:
            val = self.get(ck)
            if val is not None:
                found[ck] = val
        return found

    def set(self, cache_key: str, payload: dict[str, Any]) -> None:
        """Persist ABSA dict to Redis (shared); only write disk when Redis is unavailable."""
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        r_client = self._get_redis()
        wrote_redis = False
        if r_client is not None:
            try:
                r_client.set(f"ecomreview:absa:{cache_key}", serialized, ex=self.ttl_sec)
                wrote_redis = True
            except Exception as exc:
                logger.debug("Redis cache write failed for %s: %s", cache_key[:12], exc)

        force_disk = os.getenv("ECOMREVIEW_DISK_CACHE_FORCE", "false").strip().lower() == "true"
        demo_mode = os.getenv("DEMO_CACHE_MODE", "true").strip().lower() != "false"
        if self.cache_dir is not None and (force_disk or (not wrote_redis and demo_mode)):
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                target = self.cache_dir / f"gemini_{cache_key}.json"
                tmp_path = self.cache_dir / f"gemini_{cache_key}.tmp.{threading.get_ident()}"
                tmp_path.write_text(serialized, encoding="utf-8")
                os.replace(tmp_path, target)
            except OSError as exc:
                logger.debug("Disk cache write skipped/failed for %s: %s", cache_key[:12], exc)

    def mset_many(self, mapping: dict[str, dict[str, Any]]) -> None:
        """Batch-persist ABSA payloads into Redis via pipeline."""
        if not mapping:
            return
        r_client = self._get_redis()
        if r_client is not None and hasattr(r_client, "pipeline"):
            try:
                pipe = r_client.pipeline()
                for ck, payload in mapping.items():
                    pipe.set(
                        f"ecomreview:absa:{ck}",
                        json.dumps(payload, ensure_ascii=False),
                        ex=self.ttl_sec,
                    )
                pipe.execute()
                return
            except Exception as exc:
                logger.debug("Redis pipeline mset failed: %s", exc)
        for ck, payload in mapping.items():
            self.set(ck, payload)

    def stats(self) -> dict[str, int]:
        """Return cache hit/miss counters for observability."""
        with self._lock:
            return {
                "hits_redis": self.hits_redis,
                "hits_disk": self.hits_disk,
                "misses": self.misses,
            }


# CreBy: MenBoyBMN
