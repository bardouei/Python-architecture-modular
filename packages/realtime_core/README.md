# RealtimeCore

Bind authenticated WebSocket connections to tenant rooms using an EventCore broker and AuthCore permissions.

```python
import asyncio
from auth_core import Principal, AccessPolicy
from event_core import LocalBroker
from realtime_core import Hub

policy = AccessPolicy({"writer": {"room.read", "room.send"}})
hub = Hub(LocalBroker(), policy)
actor = Principal("sample", "demo", frozenset({"writer"}))
assert asyncio.run(hub.publish(actor, "demo", "news", "Hello")) == 0
```

After checking origin, authenticating the connection and authorizing the requested room, call `await hub.serve(socket, principal, tenant, room)`. The client sends a JSON object with one text field. Messages carry the server-derived sender. Text is limited to 4096 UTF-8 bytes. Configure frame limits at the ASGI server and close connections when sessions expire. Use `RedisBroker` for cross-process fan-out. `local_users` reports only this worker’s connected users.
