import asyncio

import httpx
import pytest
from base_core.observability import trace
from network_core import (
    CircuitBreaker,
    CircuitOpen,
    CircuitState,
    ConnectionPool,
    HTTPClient,
    NetworkError,
    NetworkRequest,
    RateLimiter,
)
from testing_core import ManualClock


async def test_burst_and_tracing():
    clock = ManualClock()
    limiter = RateLimiter(2, burst=2, clock=clock, sleep=clock.sleep)
    seen = []

    def handler(req):
        seen.append((clock(), req.headers["traceparent"]))
        return httpx.Response(200)

    with trace("entry") as root:
        async with HTTPClient(
            "https://test.invalid",
            rate_limiter=limiter,
            propagate_trace=True,
            transport=httpx.MockTransport(handler),
        ) as client:
            await client.send_multiple([NetworkRequest("/")] * 5)
    assert [t for t, _ in seen] == [0, 0, 0.5, 1, 1.5]
    assert all(root.trace_id in header for _, header in seen)
    for fn in (
        lambda: RateLimiter(0),
        lambda: ConnectionPool(1, 2).limits(),
        lambda: CircuitBreaker(0),
    ):
        with pytest.raises(ValueError):
            fn()


async def test_circuit_recovers_only_after_a_single_probe():
    clock = ManualClock()
    circuit = CircuitBreaker(2, 15, clock=clock)
    calls = 0
    release = asyncio.Event()
    entered = asyncio.Event()

    async def handler(req):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("delayed")
        if calls == 2:
            return httpx.Response(503)
        entered.set()
        await release.wait()
        return httpx.Response(200)

    async with HTTPClient(
        "https://svc.invalid", retries=0, circuit=circuit, transport=httpx.MockTransport(handler)
    ) as client:
        for _ in range(2):
            with pytest.raises(NetworkError):
                await client.send(NetworkRequest("/"))
        assert circuit.state == CircuitState.OPEN
        with pytest.raises(CircuitOpen):
            await client.send(NetworkRequest("/"))
        assert calls == 2
        clock.advance(15)
        assert circuit.state == CircuitState.HALF_OPEN
        probe = asyncio.create_task(client.send(NetworkRequest("/")))
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(CircuitOpen):
            await client.send(NetworkRequest("/"))
        probe.cancel()
        with pytest.raises(asyncio.CancelledError):
            await probe
        release.set()
        await client.send(NetworkRequest("/"))
        assert circuit.state == CircuitState.CLOSED and calls == 4


def test_late_success_does_not_close_circuit():
    circuit = CircuitBreaker(1)
    with circuit.attempt():
        with pytest.raises(NetworkError), circuit.attempt():
            raise NetworkError("failed", status_code=500)
    assert circuit.state == CircuitState.OPEN
