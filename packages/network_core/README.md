# NetworkCore

Install `modular-network-core` with its local dependency `modular-base-core`. This client uses HTTPX. Use a single application-lifetime client per origin and credential scope.

```python
import asyncio
import httpx
from network_core import HTTPClient, NetworkCache, NetworkRequest


async def main():
    fake = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    async with HTTPClient(
        "https://example.invalid/v1/", transport=fake, cache=NetworkCache()
    ) as api:
        request = NetworkRequest("posts", query={"term": "C++"}, cache_public=True)
        assert (await api.send(request)).json() == {"ok": True}


asyncio.run(main())
```

- A leading slash resolves from the origin. Absolute URLs, origin changes and automatic redirects are blocked. Explicit cookies may be supplied by a session adapter. The client does not retain response cookies or inherit system proxy settings.
- Inject a `TokenProvider` for bearer authentication. Implement async `token()` and `refresh()`. Concurrent 401 responses coordinate a single refresh when the token changes. Async request and response hooks receive HTTPX objects.
- Only bodyless GET and HEAD requests are automatically replayed on selected transport failures, 429, 502, 503 or 504. The default allows one transient retry. Retry-After beyond 30 seconds is returned as a `NetworkError` without waiting. A token refresh may cause one additional read. Use explicit idempotency at the feature boundary for writes.
- Set `cache_public=True` only for genuinely public reads with no credentials in the URL. The bounded in-memory cache excludes nonstandard headers, private responses, Set-Cookie and no-store. Use a separate StorageCore cache for persistent application data.
- `send_multiple` preserves input order and uses TaskGroup cancellation. Individual calls accept a priority. The queue respects the configured concurrency limit. Higher numbers are served first among waiting requests.
- `await client.download("/file", path)` streams to a sibling temporary file and replaces the destination after success. `await client.upload("/files", path, fields={"name":"sample"})` sends multipart. Omit fields for raw uploads. Both upload modes buffer up to 20 MiB of encoded content.
- Install the `websocket` extra for `async with websocket(url) as connection`. It opens a separate direct connection with explicit headers. Reconnection and command replay belong to the consumer.

## Connection and failure policy

```python
import asyncio
import httpx
from network_core import HTTPClient, ConnectionPool, CircuitBreaker, RateLimiter, NetworkRequest


async def main():
    async with HTTPClient(
        "https://catalog.invalid/",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
        pool=ConnectionPool(maximum=16, keepalive=8, idle_seconds=20),
        rate_limiter=RateLimiter(10, burst=2),
        circuit=CircuitBreaker(failures=3, cooldown=10),
        propagate_trace=True,
    ) as client:
        assert (await client.send(NetworkRequest("items"))).status_code == 200


asyncio.run(main())
```

These controls apply to HTTP calls, including transfers. The rate limiter charges individual attempts. The optional circuit counts transport failures and 5xx responses, rejects new attempts while open and allows a single recovery probe. Use one limiter and circuit per upstream and event loop. They are local to the worker. Enable trace propagation only for trusted upstreams. An injected HTTPX transport manages its own connection limits.
