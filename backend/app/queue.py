"""Job queue + distributed locks.

Uses Upstash Redis over its REST API (works from serverless functions, no
TCP connection to keep alive). Falls back to an in-process queue for local
development and tests. Locally, docker-compose runs a real Redis plus an
Upstash-compatible REST proxy so the same code path is exercised.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol

import httpx

from app.config import get_settings

QUEUE_KEY = "autofix:queue"


class Queue(Protocol):
    async def enqueue(self, incident_id: str) -> None: ...
    async def dequeue(self) -> str | None: ...
    async def size(self) -> int: ...
    async def acquire_lock(self, name: str, ttl_seconds: int) -> bool: ...
    async def release_lock(self, name: str) -> None: ...
    async def ping(self) -> bool: ...


class UpstashQueue:
    backend = "upstash"

    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self.token = token

    async def _cmd(self, *args: Any) -> Any:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(self.url, json=[str(a) for a in args],
                                     headers={"Authorization": f"Bearer {self.token}"})
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(data["error"])
            return data.get("result")

    async def enqueue(self, incident_id: str) -> None:
        # LREM first so an incident is never queued twice
        await self._cmd("LREM", QUEUE_KEY, 0, incident_id)
        await self._cmd("LPUSH", QUEUE_KEY, incident_id)

    async def dequeue(self) -> str | None:
        return await self._cmd("RPOP", QUEUE_KEY)

    async def size(self) -> int:
        return int(await self._cmd("LLEN", QUEUE_KEY) or 0)

    async def acquire_lock(self, name: str, ttl_seconds: int) -> bool:
        res = await self._cmd("SET", f"lock:{name}", str(time.time()), "NX", "EX", ttl_seconds)
        return res == "OK"

    async def release_lock(self, name: str) -> None:
        await self._cmd("DEL", f"lock:{name}")

    async def ping(self) -> bool:
        try:
            return (await self._cmd("PING")) == "PONG"
        except Exception:
            return False


class MemoryQueue:
    backend = "memory"

    def __init__(self) -> None:
        self._items: list[str] = []
        self._locks: dict[str, float] = {}
        self._mutex = asyncio.Lock()

    async def enqueue(self, incident_id: str) -> None:
        async with self._mutex:
            if incident_id in self._items:
                self._items.remove(incident_id)
            self._items.insert(0, incident_id)

    async def dequeue(self) -> str | None:
        async with self._mutex:
            return self._items.pop() if self._items else None

    async def size(self) -> int:
        return len(self._items)

    async def acquire_lock(self, name: str, ttl_seconds: int) -> bool:
        async with self._mutex:
            now = time.time()
            exp = self._locks.get(name)
            if exp and exp > now:
                return False
            self._locks[name] = now + ttl_seconds
            return True

    async def release_lock(self, name: str) -> None:
        self._locks.pop(name, None)

    async def ping(self) -> bool:
        return True


_queue: Queue | None = None


def get_queue() -> Queue:
    global _queue
    if _queue is None:
        s = get_settings()
        if s.upstash_redis_rest_url and s.upstash_redis_rest_token:
            _queue = UpstashQueue(s.upstash_redis_rest_url, s.upstash_redis_rest_token)
        else:
            _queue = MemoryQueue()
    return _queue


def set_queue(q: Queue | None) -> None:
    global _queue
    _queue = q
