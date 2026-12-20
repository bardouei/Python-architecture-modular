# EventCore

Publish JSON events and subscribe asynchronously with independent consumers. Trace context can follow each event into a handler.

```python
import asyncio
from event_core import Event, LocalBroker


async def main():
    broker = LocalBroker(capacity=16)
    async with broker.subscribe("items") as stream:
        await broker.publish("items", Event("created", {"id": 4}))
        assert (await anext(stream)).data == {"id": 4}


asyncio.run(main())
```

Use `RedisBroker(client, prefix)` with an application-owned async Redis client for cross-process delivery. Use `dispatch` to handle incoming events in a trace scope. Event bodies are limited to 64 KiB. Local saturation raises `asyncio.QueueFull` before fan-out. Subscribers only receive events while connected. Use a durable queue when consumers need retries or replay.
