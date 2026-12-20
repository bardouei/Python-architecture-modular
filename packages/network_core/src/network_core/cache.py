import time
from collections import OrderedDict
from collections.abc import Callable

import httpx

from .models import NetworkResponse

type CacheKey = tuple[str, tuple[tuple[str, str], ...]]


class NetworkCache:
    """Opt-in, per-client public GET cache. The server may shorten our TTL."""

    def __init__(
        self, ttl: float = 300, capacity: int = 128, *, clock: Callable[[], float] = time.monotonic
    ):
        if ttl <= 0 or capacity < 1:
            raise ValueError("Invalid cache policy")
        self._clock = clock
        self._ttl = ttl
        self._capacity = capacity
        self._values: OrderedDict[CacheKey, tuple[float, NetworkResponse]] = OrderedDict()

    @staticmethod
    def key(request: httpx.Request) -> CacheKey | None:
        public_headers = {
            "accept",
            "accept-language",
            "accept-encoding",
            "host",
            "user-agent",
            "connection",
        }
        if request.method != "GET" or set(request.headers) - public_headers:
            return None
        return str(request.url), tuple(sorted(request.headers.multi_items()))

    def get(self, key: CacheKey) -> NetworkResponse | None:
        entry = self._values.get(key)
        if entry is None:
            return None
        if entry[0] <= self._clock():
            del self._values[key]
            return None
        self._values.move_to_end(key)
        return entry[1]

    def store(self, key: CacheKey, response: NetworkResponse) -> None:
        headers = httpx.Headers(response.headers)
        if response.status_code != 200 or "set-cookie" in headers or "*" in headers.get("vary", ""):
            return
        ttl = self._ttl
        for item in headers.get("cache-control", "").lower().split(","):
            directive, _, value = item.strip().partition("=")
            if directive in {"private", "no-store", "no-cache"}:
                return
            if directive == "max-age":
                try:
                    ttl = min(ttl, int(value.strip('"')) - int(headers.get("age", "0")))
                except ValueError:
                    return
        if ttl <= 0:
            return
        self._values[key] = (self._clock() + ttl, response)
        self._values.move_to_end(key)
        if len(self._values) > self._capacity:
            self._values.popitem(last=False)

    def clear(self) -> None:
        self._values.clear()
