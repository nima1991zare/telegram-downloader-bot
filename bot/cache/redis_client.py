"""Redis connection pool + helpers for fast cache lookups and rate limiting."""
from __future__ import annotations

import time

from redis.asyncio import ConnectionPool, Redis

from bot.config import settings

# A leaky-bucket rate limiter implemented as an atomic Lua script.
# State per key: {tokens, ts}. Tokens leak back at `rate` per second up to
# `capacity`. Each request costs 1 token. Returns 1 if allowed else 0.
_LEAKY_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then
    tokens = capacity
    ts = now
end

local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)

local allowed = 0
if tokens >= 1 then
    tokens = tokens - 1
    allowed = 1
end

redis.call('HMSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, ttl)
return allowed
"""


class RedisCache:
    def __init__(self) -> None:
        self._pool: ConnectionPool | None = None
        self._redis: Redis | None = None
        self._bucket_sha: str | None = None

    async def connect(self) -> None:
        self._pool = ConnectionPool.from_url(
            settings.redis_url, decode_responses=True, max_connections=50
        )
        self._redis = Redis(connection_pool=self._pool)
        await self._redis.ping()
        self._bucket_sha = await self._redis.script_load(_LEAKY_BUCKET_LUA)

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
        if self._pool is not None:
            await self._pool.disconnect()

    @property
    def client(self) -> Redis:
        if self._redis is None:
            raise RuntimeError("Redis is not connected. Call connect() first.")
        return self._redis

    # ---- Hot file_id cache (fast path before PostgreSQL) ----
    def _file_key(self, url_hash: str, media_type: str, quality: str) -> str:
        return f"file:{url_hash}:{media_type}:{quality}"

    async def get_file_id(
        self, url_hash: str, media_type: str, quality: str
    ) -> str | None:
        return await self.client.get(self._file_key(url_hash, media_type, quality))

    async def set_file_id(
        self,
        url_hash: str,
        media_type: str,
        quality: str,
        file_id: str,
        ttl: int = 7 * 24 * 3600,
    ) -> None:
        await self.client.set(
            self._file_key(url_hash, media_type, quality), file_id, ex=ttl
        )

    # ---- Leaky-bucket rate limiting ----
    async def allow_request(
        self, user_id: int, capacity: int = 5, rate: float = 0.5, ttl: int = 120
    ) -> bool:
        """
        capacity: burst size (tokens).
        rate: tokens refilled per second (0.5 => 1 token / 2s sustained).
        """
        key = f"rl:{user_id}"
        now = time.time()
        if self._bucket_sha is None:
            self._bucket_sha = await self.client.script_load(_LEAKY_BUCKET_LUA)
        try:
            result = await self.client.evalsha(
                self._bucket_sha, 1, key, capacity, rate, now, ttl
            )
        except Exception:
            # Fallback: reload script (e.g. after Redis restart / SCRIPT FLUSH)
            self._bucket_sha = await self.client.script_load(_LEAKY_BUCKET_LUA)
            result = await self.client.evalsha(
                self._bucket_sha, 1, key, capacity, rate, now, ttl
            )
        return bool(int(result))

    # ---- Generic processing lock (dedupe concurrent identical requests) ----
    async def acquire_lock(self, name: str, ttl: int = 300) -> bool:
        return bool(await self.client.set(f"lock:{name}", "1", nx=True, ex=ttl))

    async def release_lock(self, name: str) -> None:
        await self.client.delete(f"lock:{name}")


redis_cache = RedisCache()
