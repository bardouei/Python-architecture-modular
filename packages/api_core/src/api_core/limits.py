"""Small, bounded per-worker throttles. Inject a shared limiter for multiple workers."""

import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Protocol

from fastapi import HTTPException, Request


class Throttle(Protocol):
    async def retry_after(self, key: str) -> float: ...


class SlidingWindow:
    """Maximum attempts per time window for each key, on one event loop."""

    def __init__(
        self,
        limit: int = 20,
        window: float = 60,
        *,
        capacity: int = 10000,
        clock: Callable[[], float] = time.monotonic,
    ):
        if limit < 1 or window <= 0 or not math.isfinite(window) or capacity < 1:
            raise ValueError("Invalid throttle settings")
        self._clock = clock
        self._limit = limit
        self._window = window
        self._capacity = capacity
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    async def retry_after(self, key: str) -> float:
        now = self._clock()
        cutoff = now - self._window
        while self._events and next(iter(self._events.values()))[-1] <= cutoff:
            self._events.popitem(last=False)
        if key not in self._events and len(self._events) >= self._capacity:
            return self._window
        history = self._events.setdefault(key, deque())
        while history and history[0] <= cutoff:
            history.popleft()
        if len(history) >= self._limit:
            return history[0] + self._window - now
        self._events.move_to_end(key)
        history.append(now)
        return 0


async def check_throttle(throttle: Throttle, request: Request) -> None:
    peer = request.client.host if request.client else "unknown"
    wait = await throttle.retry_after(peer)
    if wait > 0:
        raise HTTPException(429, headers={"Retry-After": str(math.ceil(wait))})
