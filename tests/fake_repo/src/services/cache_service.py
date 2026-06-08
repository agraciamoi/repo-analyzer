"""
Cache service — async Redis-based caching layer.

Demonstrates async context managers, custom decorators,
stacked decorators, and class-level async methods.
"""

from __future__ import annotations

import json
import functools
import hashlib
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Optional, TypeVar, ParamSpec

logger = logging.getLogger(__name__)

P = ParamSpec("P")
R = TypeVar("R")


# ─────────────────────────────────────────────────────────────
# Custom decorators
# ─────────────────────────────────────────────────────────────


def log_execution(func: Callable[P, R]) -> Callable[P, R]:
    """Decorator that logs function entry and exit."""

    @functools.wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        logger.debug("Entering %s", func.__name__)
        start = time.monotonic()
        try:
            result = await func(*args, **kwargs)
            elapsed = (time.monotonic() - start) * 1000
            logger.debug("Exiting %s (%.1fms)", func.__name__, elapsed)
            return result
        except Exception as e:
            logger.error("Error in %s: %s", func.__name__, e)
            raise

    return wrapper


def retry(max_attempts: int = 3, backoff: float = 0.5):
    """Decorator factory for retry with exponential backoff."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            last_exc = None
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    wait = backoff * (2 ** attempt)
                    logger.warning(
                        "Attempt %d/%d for %s failed, retrying in %.1fs",
                        attempt + 1, max_attempts, func.__name__, wait,
                    )
                    import asyncio
                    await asyncio.sleep(wait)
            raise last_exc

        return wrapper

    return decorator


def cache_result(ttl_seconds: int = 300):
    """Decorator factory for caching async function results."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        _cache: dict[str, tuple[float, R]] = {}

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            key = _make_cache_key(func.__name__, args, kwargs)
            now = time.time()

            if key in _cache:
                cached_at, value = _cache[key]
                if now - cached_at < ttl_seconds:
                    logger.debug("Cache hit for %s", func.__name__)
                    return value

            result = await func(*args, **kwargs)
            _cache[key] = (now, result)
            return result

        wrapper.invalidate = lambda: _cache.clear()
        return wrapper

    return decorator


def _make_cache_key(func_name: str, args: tuple, kwargs: dict) -> str:
    """Generate a deterministic cache key from function arguments."""
    raw = f"{func_name}:{args}:{sorted(kwargs.items())}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# ─────────────────────────────────────────────────────────────
# Async cache service
# ─────────────────────────────────────────────────────────────


class CacheService:
    """
    In-memory async cache with TTL support.

    In production this would wrap Redis, but for now it uses a dict
    to avoid the Redis dependency during development.
    """

    def __init__(self, default_ttl: int = 300) -> None:
        self._store: dict[str, tuple[float, str]] = {}
        self._default_ttl = default_ttl
        self._hits = 0
        self._misses = 0

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[CacheService]:
        """Async context manager for cache operations."""
        logger.debug("Opening cache connection")
        try:
            yield self
        finally:
            logger.debug("Closing cache connection (hits=%d, misses=%d)", self._hits, self._misses)

    @log_execution
    async def get(self, key: str) -> Optional[str]:
        """Get value from cache, returns None if expired or missing."""
        if key in self._store:
            stored_at, value = self._store[key]
            if time.time() - stored_at < self._default_ttl:
                self._hits += 1
                return value
            else:
                del self._store[key]

        self._misses += 1
        return None

    @log_execution
    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Store value with optional custom TTL."""
        serialized = json.dumps(value) if not isinstance(value, str) else value
        self._store[key] = (time.time(), serialized)

    @log_execution
    async def delete(self, key: str) -> bool:
        """Remove key from cache. Returns True if key existed."""
        return self._store.pop(key, None) is not None

    async def clear(self) -> None:
        """Remove all entries."""
        self._store.clear()
        self._hits = 0
        self._misses = 0

    @property
    def stats(self) -> dict[str, int]:
        total = self._hits + self._misses
        return {
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / total * 100, 1) if total > 0 else 0,
            "size": len(self._store),
        }

    # ── Stacked decorators example ──

    @staticmethod
    @cache_result(ttl_seconds=60)
    @retry(max_attempts=2)
    @log_execution
    async def fetch_external_config(url: str) -> dict:
        """
        Fetch config from external source.
        Stacked decorators: staticmethod + cache + retry + logging.
        """
        import httpx
        async with httpx.AsyncClient() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()
