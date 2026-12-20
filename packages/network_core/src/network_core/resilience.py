"""Client-side controls for a single upstream on one asyncio event loop."""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

import httpx

from .models import NetworkError


class RateLimiter:
    """Token bucket. Charge each actual attempt, including retries."""

    def __init__(
        self,
        per_second: float,
        *,
        burst: int = 1,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        if not math.isfinite(per_second) or per_second <= 0 or burst < 1:
            raise ValueError("Rate and burst must be positive")
        self._rate = per_second
        self._capacity = burst
        self._clock = clock
        self._sleep = sleep
        self._tokens = float(burst)
        self._last = clock()
        self._waiters = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._waiters:
            while True:
                now = self._clock()
                self._tokens = min(
                    self._capacity, self._tokens + max(0, now - self._last) * self._rate
                )
                self._last = now
                if self._tokens >= 1 - 1e-10:
                    self._tokens = max(0, self._tokens - 1)
                    return
                await self._sleep((1 - self._tokens) / self._rate)


class CircuitOpen(NetworkError):
    pass


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """Only one recovery probe may pass. Old completions cannot close a new circuit."""

    def __init__(
        self,
        failures: int = 5,
        cooldown: float = 30,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        if failures < 1 or cooldown <= 0 or not math.isfinite(cooldown):
            raise ValueError("Invalid circuit configuration")
        self._threshold = failures
        self._cooldown = cooldown
        self._clock = clock
        self._failures = 0
        self._until = 0.0
        self._epoch = 0
        self._state = CircuitState.CLOSED

    @property
    def state(self) -> CircuitState:
        if self._state == CircuitState.OPEN and self._clock() >= self._until:
            return CircuitState.HALF_OPEN
        return self._state

    def _trip(self) -> None:
        self._epoch += 1
        self._state = CircuitState.OPEN
        self._until = self._clock() + self._cooldown

    @contextmanager
    def attempt(self) -> Iterator[None]:
        probe = self._state != CircuitState.CLOSED
        if probe:
            if self._state == CircuitState.HALF_OPEN or self._clock() < self._until:
                raise CircuitOpen(
                    "Upstream circuit is open", retry_after=max(0, self._until - self._clock())
                )
            self._state = CircuitState.HALF_OPEN
        epoch = self._epoch
        outcome: bool | None = None
        try:
            yield
            outcome = True
        except httpx.TransportError:
            outcome = False
            raise
        except NetworkError as exc:
            outcome = exc.status_code is not None and exc.status_code < 500
            raise
        finally:
            if self._epoch == epoch:
                if outcome is True:
                    self._failures = 0
                    self._state = CircuitState.CLOSED
                elif outcome is False:
                    self._failures += 1
                    if probe or self._failures >= self._threshold:
                        self._trip()
                elif probe:
                    # Cancellation is not evidence that the upstream is healthy.
                    self._state = CircuitState.OPEN


@dataclass(frozen=True, slots=True)
class ConnectionPool:
    maximum: int = 32
    keepalive: int = 12
    idle_seconds: float = 15.0

    def limits(self) -> httpx.Limits:
        if (
            self.maximum < 1
            or not 0 <= self.keepalive <= self.maximum
            or not math.isfinite(self.idle_seconds)
            or self.idle_seconds <= 0
        ):
            raise ValueError("Invalid connection pool settings")
        return httpx.Limits(
            max_connections=self.maximum,
            max_keepalive_connections=self.keepalive,
            keepalive_expiry=self.idle_seconds,
        )
