import asyncio
import math
import time
from collections import deque
from typing import Deque, Dict, Tuple


class RateLimiter:
    """In-memory sliding-window rate limiter for the single backend instance."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._memory: Dict[str, Deque[float]] = {}
        self._lock = asyncio.Lock()

    @property
    def active_backend(self) -> str:
        return "memory"

    async def check(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        if limit <= 0 or window_seconds <= 0:
            return True, 0
        now = self._clock()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._memory.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            if len(self._memory) > 10000:
                empty = [name for name, values in self._memory.items() if not values or values[-1] <= cutoff]
                for name in empty[:1000]:
                    self._memory.pop(name, None)
            return True, 0

    async def close(self) -> None:
        return None
