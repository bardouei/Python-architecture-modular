"""JSON events with bounded in-process fan-out and Redis Pub/Sub."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol
from uuid import uuid4

from base_core.observability import current_span, trace
from redis.asyncio import Redis


def _check(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9._:-]{1,256}", value):
        raise ValueError("Invalid event topic or name")
    return value


def _parent() -> str | None:
    span = current_span()
    return span.traceparent if span else None


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any] = field(repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)
    traceparent: str | None = field(default_factory=_parent)

    def __post_init__(self) -> None:
        _check(self.name)
        _check(self.id)
        if not isinstance(self.data, dict) or (
            self.traceparent is not None and not isinstance(self.traceparent, str)
        ):
            raise ValueError("Invalid event")

    def encode(self) -> bytes:
        body = json.dumps(asdict(self), allow_nan=False, ensure_ascii=False).encode()
        if len(body) > 65536:
            raise ValueError("Event exceeds 64 KiB")
        return body

    @classmethod
    def decode(cls, raw: bytes) -> "Event":
        if len(raw) > 65536:
            raise ValueError("Event exceeds 64 KiB")
        item = json.loads(raw)
        if not isinstance(item, dict) or set(item) != {"name", "data", "id", "traceparent"}:
            raise ValueError("Invalid event envelope")
        return cls(**item)


class Broker(Protocol):
    async def publish(self, topic: str, event: Event) -> int: ...
    def subscribe(self, topic: str) -> AbstractAsyncContextManager[AsyncIterator[Event]]: ...


class LocalBroker:
    def __init__(self, capacity: int = 128):
        if capacity < 1:
            raise ValueError("Queue capacity must be positive")
        self._capacity = capacity
        self._topics: dict[str, set[asyncio.Queue[bytes]]] = {}

    async def publish(self, topic: str, event: Event) -> int:
        message = event.encode()
        targets = self._topics.get(_check(topic), set())
        if any(queue.full() for queue in targets):
            raise asyncio.QueueFull
        for queue in targets:
            queue.put_nowait(message)
        return len(targets)

    @asynccontextmanager
    async def subscribe(self, topic: str) -> AsyncIterator[AsyncIterator[Event]]:
        queue: asyncio.Queue[bytes] = asyncio.Queue(self._capacity)
        group = self._topics.setdefault(_check(topic), set())
        group.add(queue)

        async def stream() -> AsyncIterator[Event]:
            while queue in group:
                yield Event.decode(await queue.get())

        try:
            yield stream()
        finally:
            group.remove(queue)
            if not group:
                del self._topics[topic]


class RedisBroker:
    """One Redis connection per active subscription. The application owns the client."""

    def __init__(self, client: Redis, prefix: str = "events"):
        self._client = client
        self._prefix = _check(prefix) + "/"

    async def publish(self, topic: str, event: Event) -> int:
        return int(await self._client.publish(self._prefix + _check(topic), event.encode()))

    @asynccontextmanager
    async def subscribe(self, topic: str) -> AsyncIterator[AsyncIterator[Event]]:
        async with self._client.pubsub() as channel:
            await channel.subscribe(self._prefix + _check(topic))
            stream = channel.listen()
            async with asyncio.timeout(10):
                ack = await anext(stream)
            if ack["type"] != "subscribe":
                raise RuntimeError("Subscription failed")

            async def messages() -> AsyncIterator[Event]:
                async for message in stream:
                    if message["type"] == "message":
                        value = message["data"]
                        yield Event.decode(value.encode() if isinstance(value, str) else value)

            yield messages()


async def dispatch(
    events: AsyncIterator[Event], handler: Callable[[Event], Awaitable[None]]
) -> None:
    async for event in events:
        with trace("event.receive", parent=event.traceparent):
            await handler(event)
