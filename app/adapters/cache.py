"""캐시 어댑터: 프로세스 메모리 TTL 캐시 / ElastiCache for Redis / 캐시 없음.

무효화는 '버전 키' 방식: 목록 키에 날짜별 버전을 넣고, 상태가 바뀌면 버전만 INCR.
KEYS/SCAN 없이 O(1)로 무효화되며 Lambda에서도 같은 방식으로 무효화합니다.
"""
import threading
import time
from typing import Any, Optional

from .base import CacheAdapter


class _Counter:
    def __init__(self):
        self.hits = 0
        self.misses = 0
        self._lock = threading.Lock()

    def record(self, hit: bool) -> None:
        with self._lock:
            if hit:
                self.hits += 1
            else:
                self.misses += 1

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses,
                "hit_rate": round(self.hits / total * 100, 1) if total else 0.0}


class LocalCacheAdapter(CacheAdapter):
    name = "local-memory"

    def __init__(self):
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self.counter = _Counter()

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            item = self._data.get(key)
            if item and (item[1] == 0 or item[1] > time.monotonic()):
                value = item[0]
            else:
                self._data.pop(key, None)
                value = None
        self.counter.record(value is not None)
        return value

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = (value, time.monotonic() + ttl_seconds if ttl_seconds else 0)

    def incr(self, key: str) -> int:
        with self._lock:
            current = int(self._data.get(key, ("0", 0))[0]) + 1
            self._data[key] = (str(current), 0)
            return current

    def raw_get(self, key: str) -> Optional[str]:
        with self._lock:
            item = self._data.get(key)
            return item[0] if item else None

    def stats(self) -> dict[str, Any]:
        return {"backend": self.name, **self.counter.stats()}


class RedisCacheAdapter(CacheAdapter):
    name = "redis"

    def __init__(self, url: str):
        import redis

        self.client = redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
        self.counter = _Counter()

    def get(self, key: str) -> Optional[str]:
        try:
            value = self.client.get(key)
        except Exception:  # Redis 장애 시 캐시 미스로 처리하고 DB 조회 (가용성 우선)
            value = None
        self.counter.record(value is not None)
        return value

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        try:
            self.client.set(key, value, ex=ttl_seconds or None)
        except Exception:
            pass

    def incr(self, key: str) -> int:
        try:
            return int(self.client.incr(key))
        except Exception:
            return 0

    def raw_get(self, key: str) -> Optional[str]:
        try:
            return self.client.get(key)
        except Exception:
            return None

    def stats(self) -> dict[str, Any]:
        info: dict[str, Any] = {"backend": self.name, **self.counter.stats()}
        try:
            server = self.client.info("stats")
            info["server_keyspace_hits"] = server.get("keyspace_hits")
            info["server_keyspace_misses"] = server.get("keyspace_misses")
        except Exception as exc:
            info["error"] = str(exc)
        return info


class NoCacheAdapter(CacheAdapter):
    name = "none"

    def get(self, key: str) -> Optional[str]:
        return None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        return None

    def incr(self, key: str) -> int:
        return 0

    def raw_get(self, key: str) -> Optional[str]:
        return None

    def stats(self) -> dict[str, Any]:
        return {"backend": self.name}
