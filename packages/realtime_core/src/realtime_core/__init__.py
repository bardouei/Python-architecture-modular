"""Authorized tenant rooms on a shared event broker."""

import asyncio
import json
import re
from collections import Counter

from auth_core import AccessPolicy, Forbidden, Principal
from event_core import Broker, Event
from starlette.websockets import WebSocket, WebSocketDisconnect


def _topic(tenant: str, room: str) -> str:
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", name) for name in (tenant, room)):
        raise ValueError("Invalid tenant or room")
    return f"rooms:{tenant}:{room}"


class Hub:
    """The host authenticates the connection and verifies origin before handing it over."""

    def __init__(self, broker: Broker, policy: AccessPolicy):
        self.broker = broker
        self.policy = policy
        self._presence: dict[str, Counter[str]] = {}

    def local_users(self, tenant: str, room: str) -> frozenset[str]:
        return frozenset(self._presence.get(_topic(tenant, room), {}))

    async def publish(self, principal: Principal, tenant: str, room: str, text: str) -> int:
        self.policy.require(principal, "room.send", tenant=tenant)
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 4096:
            raise ValueError("Invalid message")
        return await self.broker.publish(
            _topic(tenant, room), Event("message", {"sender": principal.subject, "text": text})
        )

    async def serve(self, socket: WebSocket, principal: Principal, tenant: str, room: str) -> None:
        try:
            self.policy.require(principal, "room.read", tenant=tenant)
            topic = _topic(tenant, room)
        except (Forbidden, ValueError):
            await socket.close(code=1008)
            return
        async with self.broker.subscribe(topic) as events:
            await socket.accept()
            users = self._presence.setdefault(topic, Counter())
            users[principal.subject] += 1

            async def incoming() -> None:
                while True:
                    message = await socket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    raw = message.get("text")
                    if not raw or len(raw) > 8192:
                        raise ValueError("Invalid message")
                    payload = json.loads(raw)
                    if not isinstance(payload, dict) or set(payload) != {"text"}:
                        raise ValueError("Expected text")
                    await self.publish(principal, tenant, room, payload["text"])

            async def outgoing() -> None:
                async for event in events:
                    async with asyncio.timeout(10):
                        await socket.send_json(
                            {"id": event.id, "type": event.name, "data": event.data}
                        )

            tasks = [asyncio.create_task(incoming()), asyncio.create_task(outgoing())]
            try:
                finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in finished:
                    task.result()
            except WebSocketDisconnect:
                pass
            except (Forbidden, ValueError, TypeError):
                await socket.close(code=1008)
            except (asyncio.QueueFull, TimeoutError):
                await socket.close(code=1013)
            finally:
                for task in tasks:
                    task.cancel()
                users[principal.subject] -= 1
                if not users[principal.subject]:
                    del users[principal.subject]
                if not users:
                    del self._presence[topic]
                await asyncio.gather(*tasks, return_exceptions=True)
