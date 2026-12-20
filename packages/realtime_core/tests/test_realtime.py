import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from auth_core import AccessPolicy, Forbidden, Principal
from event_core import LocalBroker
from realtime_core import Hub
from starlette.websockets import WebSocket


def create():
    return Hub(
        LocalBroker(), AccessPolicy({"viewer": {"room.read"}, "author": {"room.read", "room.send"}})
    )


@asynccontextmanager
async def connect(hub, role, tenant="north"):
    inbound, outbound = asyncio.Queue(), asyncio.Queue()
    socket = WebSocket({"type": "websocket"}, inbound.get, outbound.put)
    await inbound.put({"type": "websocket.connect"})
    task = asyncio.create_task(
        hub.serve(socket, Principal("alice", tenant, frozenset({role})), "north", "status")
    )

    async def receive():
        return await asyncio.wait_for(outbound.get(), 2)

    async def send(payload):
        await inbound.put({"type": "websocket.receive", "text": json.dumps(payload)})

    try:
        yield send, receive, task
    finally:
        if not task.done():
            await inbound.put({"type": "websocket.disconnect", "code": 1000})
        if not task.cancelled():
            await asyncio.wait_for(task, 2)


async def test_websocket_lifecycle():
    hub = create()
    async with connect(hub, "author") as (send, read, t), connect(hub, "viewer") as (_, listen, _):
        assert (await read())["type"] == (await listen())["type"] == "websocket.accept"
        await send({"text": "hello"})
        event = json.loads((await read())["text"])
        assert event == json.loads((await listen())["text"])
        assert event["data"] == {"sender": "alice", "text": "hello"}
        assert hub.local_users("north", "status") == {"alice"}
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        assert hub.local_users("north", "status") == {"alice"}
    assert not hub.local_users("north", "status")
    async with connect(hub, "author", "south") as (_, read, _):
        assert (await read())["code"] == 1008
    for role, message in (
        ("viewer", {"text": "no"}),
        ("author", {"sender": "bob"}),
        ("author", {"text": ""}),
    ):
        async with connect(hub, role) as (send, read, _):
            await read()
            await send(message)
            assert (await read())["code"] == 1008
    assert not hub.local_users("north", "status")


async def test_tenant():
    hub = create()
    user = Principal("bob", "a", frozenset({"author"}))
    with pytest.raises(Forbidden):
        await hub.publish(user, "b", "room", "test")
    with pytest.raises(ValueError):
        await hub.publish(user, "a", "bad:name", "test")


@pytest.mark.parametrize("failure,expected", [(asyncio.QueueFull(), 1013), (ValueError(), 1008)])
async def test_sender_errors(failure, expected, monkeypatch):
    hub = create()

    async def fail(*args):
        raise failure

    monkeypatch.setattr(hub, "publish", fail)
    async with connect(hub, "author") as (send, read, _):
        await read()
        await send({"text": "example"})
        assert (await read())["code"] == expected
    assert not hub.local_users("north", "status")
