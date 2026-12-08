"""Distributed Redis resilience controls for multi-user AI workloads.

Provides:
- `RedisConcurrencyGate`: TTL-leased distributed semaphore preventing concurrent LLM overload.
- `RedisTokenBucketLimiter`: Global RPM rate limiter shared across API and RQ workers.
- `RedisSharedCircuitBreaker`: Cross-worker model cooldown registry on 429/503 errors.
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

_LOCAL_SEMAPHORES: dict[str, threading.Semaphore] = {}
_LOCAL_SEM_LOCK = threading.Lock()
_LOCAL_CB_UNTIL: dict[str, float] = {}
_LOCAL_CB_LOCK = threading.Lock()


def get_shared_redis_client() -> Any | None:
    """Return a live Redis client if REDIS_URL is configured and reachable."""
    if os.getenv("ECOMREVIEW_REDIS_RESILIENCE_DISABLE", "false").strip().lower() == "true":
        return None
    redis_url = os.getenv("REDIS_URL", "").strip()
    if not redis_url:
        return None
    try:
        import redis

        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
            decode_responses=True,
        )
        client.ping()
        return client
    except Exception as exc:
        logger.debug("Redis unavailable for AI resilience controls: %s", exc)
        return None


def _get_local_semaphore(name: str, limit: int) -> threading.Semaphore:
    key = f"{name}:{limit}"
    with _LOCAL_SEM_LOCK:
        sem = _LOCAL_SEMAPHORES.get(key)
        if sem is None:
            sem = threading.Semaphore(max(1, int(limit)))
            _LOCAL_SEMAPHORES[key] = sem
        return sem


class RedisConcurrencyGate:
    """TTL-leased distributed semaphore via Redis ZSET with in-process fallback."""

    def __init__(
        self,
        resource: str = "gemini",
        max_concurrent: int | None = None,
        lease_ttl_sec: float = 90.0,
        acquire_timeout_sec: float = 45.0,
        redis_client: Any | None = None,
    ) -> None:
        self.resource = resource.strip().lower()
        if max_concurrent is not None:
            self.max_concurrent = max(1, int(max_concurrent))
        elif self.resource == "ollama":
            raw = os.getenv("ECOMREVIEW_MAX_CONCURRENT_OLLAMA", "1").strip()
            self.max_concurrent = max(1, int(raw)) if raw.isdigit() else 1
        else:
            raw = os.getenv("ECOMREVIEW_MAX_CONCURRENT_GEMINI", "4").strip()
            self.max_concurrent = max(1, int(raw)) if raw.isdigit() else 4
        self.lease_ttl_sec = max(10.0, float(lease_ttl_sec))
        self.acquire_timeout_sec = max(1.0, float(acquire_timeout_sec))
        self._redis = redis_client
        self._zset_key = f"ecomreview:ai_sem:{self.resource}"

    def _client(self) -> Any | None:
        return self._redis if self._redis is not None else get_shared_redis_client()

    def _try_acquire_redis(self, client: Any, token: str) -> bool:
        now = time.time()
        exp = now + self.lease_ttl_sec
        pipe = client.pipeline()
        pipe.zremrangebyscore(self._zset_key, "-inf", now)
        pipe.zcard(self._zset_key)
        _, current_count = pipe.execute()
        if int(current_count) < self.max_concurrent:
            client.zadd(self._zset_key, {token: exp})
            client.expire(self._zset_key, int(self.lease_ttl_sec) + 30)
            # Guard against race conditions where two workers added simultaneously
            rank = client.zrank(self._zset_key, token)
            if rank is not None and int(rank) < self.max_concurrent:
                return True
            client.zrem(self._zset_key, token)
        return False

    @contextmanager
    def acquire(self) -> Iterator[bool]:
        """Acquire a concurrency slot, waiting smoothly if the system is busy."""
        client = self._client()
        if client is not None:
            token = f"{os.getpid()}:{threading.get_ident()}:{uuid.uuid4().hex[:8]}"
            deadline = time.monotonic() + self.acquire_timeout_sec
            acquired = False
            while time.monotonic() < deadline:
                try:
                    if self._try_acquire_redis(client, token):
                        acquired = True
                        break
                except Exception as exc:
                    logger.debug("Redis semaphore fallback triggered: %s", exc)
                    client = None
                    break
                time.sleep(0.15 + random.uniform(0.02, 0.12))

            if client is not None:
                try:
                    yield acquired
                finally:
                    if acquired:
                        try:
                            client.zrem(self._zset_key, token)
                        except Exception:
                            pass
                return

        sem = _get_local_semaphore(self.resource, self.max_concurrent)
        got = sem.acquire(timeout=self.acquire_timeout_sec)
        try:
            yield got
        finally:
            if got:
                sem.release()


class RedisTokenBucketLimiter:
    """Global per-minute LLM RPM gate shared across API and RQ workers."""

    def __init__(
        self,
        resource: str = "gemini",
        max_rpm: int | None = None,
        redis_client: Any | None = None,
    ) -> None:
        self.resource = resource.strip().lower()
        if max_rpm is not None:
            self.max_rpm = max(1, int(max_rpm))
        else:
            raw = os.getenv("ECOMREVIEW_GEMINI_MAX_RPM", "45").strip()
            self.max_rpm = max(1, int(raw)) if raw.isdigit() else 45
        self._redis = redis_client

    def wait_for_slot(self, max_wait_sec: float = 15.0) -> bool:
        """Consume 1 RPM token; wait briefly if current minute window is full."""
        client = self._redis if self._redis is not None else get_shared_redis_client()
        if client is None:
            return True
        deadline = time.monotonic() + max_wait_sec
        while time.monotonic() < deadline:
            bucket = int(time.time() // 60)
            rkey = f"ecomreview:ai_rpm:{self.resource}:{bucket}"
            try:
                cnt = int(client.incr(rkey))
                if cnt == 1:
                    client.expire(rkey, 70)
                if cnt <= self.max_rpm:
                    return True
            except Exception:
                return True
            time.sleep(0.5 + random.uniform(0.05, 0.25))
        return False


class RedisSharedCircuitBreaker:
    """Shared model cooldown registry in Redis so all workers skip 429/503 models."""

    def __init__(self, redis_client: Any | None = None) -> None:
        self._redis = redis_client

    def _client(self) -> Any | None:
        return self._redis if self._redis is not None else get_shared_redis_client()

    def is_open(self, model_id: str) -> bool:
        """Return True if `model_id` is currently in shared cooldown."""
        key = f"ecomreview:cb:model:{model_id.strip()}"
        client = self._client()
        if client is not None:
            try:
                if client.exists(key):
                    return True
            except Exception:
                pass
        with _LOCAL_CB_LOCK:
            return time.monotonic() < _LOCAL_CB_UNTIL.get(key, 0.0)

    def trip(self, model_id: str, cooldown_sec: float = 90.0) -> None:
        """Mark `model_id` as cooling down across all workers."""
        ttl = max(5, int(cooldown_sec))
        key = f"ecomreview:cb:model:{model_id.strip()}"
        with _LOCAL_CB_LOCK:
            _LOCAL_CB_UNTIL[key] = time.monotonic() + float(ttl)
        client = self._client()
        if client is not None:
            try:
                client.set(key, "1", ex=ttl)
            except Exception:
                pass


def reset_ai_resilience_state() -> None:
    """Clear in-process AI circuit breaker cooldowns (intended for test isolation)."""
    with _LOCAL_CB_LOCK:
        _LOCAL_CB_UNTIL.clear()


# CreBy: MenBoyBMN
