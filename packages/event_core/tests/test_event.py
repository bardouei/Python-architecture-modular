import asyncio
import os
from uuid import uuid4

import pytest
from base_core.observability import current_span, trace
from event_core import Event, LocalBroker, RedisBroker, dispatch
from redis.asyncio import Redis


async def exercise(broker):
    with trace("parent") as parent:
        event = Event("changed", {"hello": "test"})
    async with broker.subscribe("topic") as one, broker.subscribe("topic") as two:
        assert await broker.publish("topic", event) == 2
        assert await asyncio.wait_for(anext(one), 2) == event
        received = await asyncio.wait_for(anext(two), 2)

        async def finite():
            yield received

        async def handler(item):
            assert current_span().trace_id == parent.trace_id

        await dispatch(finite(), handler)
    assert await broker.publish("topic", event) == 0


async def test_local():
    broker = LocalBroker(1)
    await exercise(broker)
    async with broker.subscribe("busy"):
        await broker.publish("busy", Event("sample", {}))
        with pytest.raises(asyncio.QueueFull):
            await broker.publish("busy", Event("sample", {}))
    for fail in (
        lambda: LocalBroker(0),
        lambda: Event("bad name", {}),
        lambda: Event("x", []),
        lambda: Event("x", {"value": "x" * 65536}).encode(),
        lambda: Event.decode(b"{}"),
        lambda: Event.decode(b"x" * 65537),
    ):
        with pytest.raises(ValueError):
            fail()


@pytest.mark.integration
async def test_redis():
    if not (url := os.getenv("MODULAR_TEST_REDIS")):
        pytest.skip("Set MODULAR_TEST_REDIS")
    async with Redis.from_url(url) as client:
        await exercise(RedisBroker(client, uuid4().hex))
