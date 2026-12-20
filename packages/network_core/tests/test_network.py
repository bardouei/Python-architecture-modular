import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from base_core import ConfigurationError
from network_core import (
    HTTPClient,
    NetworkCache,
    NetworkError,
    NetworkRequest,
    RequestQueue,
    websocket,
)
from websockets.asyncio.server import serve

BASE = "https://test.invalid/api/"


async def test_requests_and_hooks():
    received = []

    async def intercept(request):
        request.headers["x-hook"] = "ok"

    def handler(request):
        received.append(request)
        return httpx.Response(200, json={"title": "Post"})

    hook = AsyncMock()
    async with HTTPClient(
        BASE, transport=httpx.MockTransport(handler), on_request=intercept, on_response=hook
    ) as client:
        value = await client.send(NetworkRequest("item", query={"q": "a+b"}, timeout=3))
        assert value.decode(lambda data: data["title"]) == "Post"
        assert str(received[0].url) == BASE + "item?q=a%2Bb"
        assert received[0].extensions["timeout"]["read"] == 3
        assert received[0].headers["x-hook"] == "ok"
        await client.send(NetworkRequest.json_request("/reports", {"index": 1}))
        assert received[-1].url.path == "/reports"
        assert received[-1].content == b'{"index": 1}'
        assert hook.await_count == 2


async def test_origin_guard():
    with pytest.raises(ConfigurationError):
        HTTPClient("file:///example")
    async with HTTPClient(
        BASE, transport=httpx.MockTransport(lambda req: pytest.fail("unexpected request"))
    ) as client:
        for path in ["https://other.invalid", "//other.invalid", "http:foo", "/\\evil"]:
            with pytest.raises(NetworkError):
                await client.send(NetworkRequest(path))


async def test_transient_and_unsafe():
    events = []
    sleep = AsyncMock()

    def handler(request):
        events.append(request.method)
        if len(events) == 1:
            raise httpx.ReadTimeout("timeout")
        if len(events) == 3:
            return httpx.Response(200)
        return httpx.Response(503, headers={"Retry-After": "1"})

    async with HTTPClient(
        BASE, transport=httpx.MockTransport(handler), retries=2, sleep=sleep
    ) as client:
        await client.send(NetworkRequest("read"))
        with pytest.raises(NetworkError) as error:
            await client.send(NetworkRequest.json_request("create", {}))
        assert error.value.status_code == 503 and error.value.retry_after == 1
    assert events == ["GET", "GET", "GET", "POST"]
    assert [c.args[0] for c in sleep.await_args_list] == [0.25, 1.0]


@pytest.mark.parametrize(
    ("headers", "hits"),
    [
        ({}, 1),
        ({"cache-control": "private"}, 2),
        ({"cache-control": "no-store"}, 2),
        ({"cache-control": "max-age=0"}, 2),
        ({"set-cookie": "test=123"}, 2),
    ],
)
async def test_cache(headers, hits):
    requests = []
    now = 1.0

    def handler(req):
        requests.append(req)
        return httpx.Response(200, headers=headers)

    cache = NetworkCache(ttl=1, clock=lambda: now)
    async with HTTPClient(BASE, transport=httpx.MockTransport(handler), cache=cache) as client:
        spec = NetworkRequest("/news", cache_public=True)
        for _ in range(2):
            await client.send(spec)
        assert len(requests) == hits
        now += 1
        await client.send(spec)
        await client.send(
            NetworkRequest("/news", headers={"Authorization": "Bearer fixture"}, cache_public=True)
        )
        assert len(requests) == hits + 2
        assert all("cookie" not in request.headers for request in requests)


async def test_concurrent_refresh():
    count = 0

    class Provider:
        token_value = "old"

        async def token(self):
            return self.token_value

        async def refresh(self):
            nonlocal count
            count += 1
            await asyncio.sleep(0.01)
            self.token_value = "new"

    def handler(request):
        if request.headers["authorization"] == "Bearer old":
            return httpx.Response(401)
        return httpx.Response(200)

    async with HTTPClient(
        BASE, tokens=Provider(), transport=httpx.MockTransport(handler)
    ) as client:
        await client.send_multiple([NetworkRequest("/read")] * 4)
    assert count == 1


async def test_bounded_ordered_batch():
    active = peak = 0

    async def handler(req):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.001 if req.url.path != "/0" else 0.01)
        active -= 1
        return httpx.Response(200, text=req.url.path)

    async with HTTPClient(BASE, max_concurrent=2, transport=httpx.MockTransport(handler)) as client:
        batch = await client.send_multiple([NetworkRequest(f"/{i}") for i in range(5)])
    assert peak == 2
    assert [r.data for r in batch] == [f"/{i}".encode() for i in range(5)]


async def test_priority_and_cancellation():
    queue = RequestQueue(1)
    events = []

    async def work(name, priority):
        async with queue.slot(priority):
            events.append(name)

    async with queue.slot():
        tasks = [
            asyncio.create_task(work(name, priority))
            for name, priority in [("a", 0), ("b", 0), ("c", 2), ("d", 3)]
        ]
        await asyncio.sleep(0)
        tasks[-1].cancel()
    await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 1)
    assert events == ["c", "a", "b"]


async def test_transfers(tmp_path):
    file = tmp_path / "test.bin"
    file.write_bytes(b"old")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(404 if req.url.path == "/missing" else 200, content=b"payload")

    async with HTTPClient(BASE, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(NetworkError):
            await client.download("/missing", file)
        assert file.read_bytes() == b"old"
        await client.download("/new", file)
        assert file.read_bytes() == b"payload"
        await client.upload("/upload", file)
        assert seen[-1].content == b"payload"
        result = await client.upload("/multipart", file, fields={"room": "A"})
        assert b'name="room"' in seen[-1].content and b'filename="test.bin"' in seen[-1].content
        with pytest.raises(NetworkError):
            result.json()
    assert list(tmp_path.iterdir()) == [file]


async def test_local_socket():
    async def echo(socket):
        await socket.send(await socket.recv())

    async with serve(echo, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with websocket(f"ws://127.0.0.1:{port}/") as client:
            await client.send("hello")
            assert await asyncio.wait_for(client.recv(), 3) == "hello"


async def test_cancel_after_handoff_preserves_capacity():
    queue = RequestQueue(1)

    async def work():
        async with queue.slot():
            return "finished"

    async with queue.slot():
        task = asyncio.create_task(work())
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.wait_for(work(), 1) == "finished"


async def test_preflight_guards(tmp_path, monkeypatch):
    from network_core import client as client_module

    monkeypatch.setattr(client_module, "_UPLOAD_LIMIT", 10)
    path = tmp_path / "local"
    path.write_bytes(b"0123456789")

    async def adapt(req):
        if req.url.path == "/host":
            req.url = httpx.URL("https://other.invalid/")
        else:
            req.method = "POST"

    async with HTTPClient(
        BASE,
        on_request=adapt,
        transport=httpx.MockTransport(lambda req: pytest.fail("unexpected request")),
    ) as client:
        for req in (
            NetworkRequest("/host"),
            NetworkRequest("/method"),
            NetworkRequest("/timeout", timeout=0),
        ):
            with pytest.raises(NetworkError):
                await client.send(req)
        with pytest.raises(NetworkError, match="Multipart"):
            await client.upload("/upload", path, fields={})
        path.write_bytes(b"01234567890")
        with pytest.raises(NetworkError, match="Upload"):
            await client.upload("/upload", path)


@pytest.mark.parametrize(
    ("retry", "seconds"), [("Sat, 01 Jan 2000 00:00:00 GMT", 0), ("invalid", None), ("300", 300)]
)
async def test_retry_after_limits(retry, seconds):
    sleep = AsyncMock()

    def handler(req):
        return httpx.Response(429, headers={"retry-after": retry})

    async with HTTPClient(BASE, transport=httpx.MockTransport(handler), sleep=sleep) as client:
        with pytest.raises(NetworkError) as error:
            await client.send(NetworkRequest("/limit"))
        assert error.value.retry_after == seconds
        assert sleep.await_count == (0 if seconds == 300 else 1)


async def test_cache_eviction_and_clear():
    with pytest.raises(ValueError):
        RequestQueue(0)
    with pytest.raises(ValueError):
        NetworkCache(ttl=0)
    calls = []

    def handler(req):
        calls.append(req.url.path)
        headers = {"cache-control": "max-age=invalid"} if req.url.path == "/bad" else {}
        return httpx.Response(200, headers=headers)

    cache = NetworkCache(capacity=1)
    async with HTTPClient(BASE, cache=cache, transport=httpx.MockTransport(handler)) as client:
        for path in ("/a", "/b", "/a", "/a", "/bad", "/bad"):
            await client.send(NetworkRequest(path, cache_public=True))
        cache.clear()
        await client.send(NetworkRequest("/a", cache_public=True))
        assert calls == ["/a", "/b", "/a", "/bad", "/bad", "/a"]
