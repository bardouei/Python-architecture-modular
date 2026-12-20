"""Small deterministic test tools. No auto-registered fixtures or real network calls."""

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from itertools import count
from typing import Any

import httpx
from app_dependencies import Dependencies, scope
from asgi_lifespan import LifespanManager
from domain_core import Email, User, UserNotFound
from network_core import NetworkRequest, NetworkResponse
from storage_core import Database, MemoryCache, NotFound


class Factory[T]:
    def __init__(self, build: Callable[[int], T], *, start: int = 1):
        self._counter = count(start)
        self._build = build

    def one(self) -> T:
        return self._build(next(self._counter))

    def many(self, size: int) -> list[T]:
        if size < 0:
            raise ValueError("Negative factory count")
        return [self.one() for _ in range(size)]


def user_factory() -> Factory[User]:
    return Factory(lambda n: User(str(n), f"Member {n}", Email(f"member-{n}@example.invalid")))


class ManualClock:
    def __init__(self, start: float = 0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("Clock cannot run backwards")
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.advance(seconds)
        await asyncio.sleep(0)


class FakeUsers:
    def __init__(self, *users: User):
        self.rows = {u.id: u for u in users}

    async def get_user(self, user_id: str) -> User:
        if user_id not in self.rows:
            raise UserNotFound("No matching fixture")
        return self.rows[user_id]


class FakeSecrets:
    """Plain memory test double. Never configure this in an application."""

    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    async def get(self, key: str) -> str:
        if key not in self._items:
            raise NotFound("Missing secret")
        return self._items[key]

    async def set(self, key: str, value: str) -> None:
        self._items[key] = value

    async def remove(self, key: str) -> None:
        self._items.pop(key, None)


class StubNetwork:
    """FIFO expectations match the complete logical request without printing secrets."""

    def __init__(self) -> None:
        self.requests: list[NetworkRequest] = []
        self._pending: deque[tuple[NetworkRequest, NetworkResponse | Exception]] = deque()

    def expect(self, request: NetworkRequest, outcome: NetworkResponse | Exception) -> None:
        self._pending.append((request, outcome))

    def expect_json(self, request: NetworkRequest, data: object) -> None:
        self.expect(
            request,
            NetworkResponse(
                200,
                json.dumps(data, allow_nan=False).encode(),
                {"content-type": "application/json"},
            ),
        )

    async def send(self, request: NetworkRequest) -> NetworkResponse:
        self.requests.append(request)
        if not self._pending or self._pending[0][0] != request:
            raise AssertionError(f"Unexpected request at position {len(self.requests)}")
        _, outcome = self._pending.popleft()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def verify(self) -> None:
        if self._pending:
            raise AssertionError(f"{len(self._pending)} network expectations were not used")


@dataclass
class Sandbox:
    database: Database
    network: StubNetwork = field(default_factory=StubNetwork)
    clock: ManualClock = field(default_factory=ManualClock)
    users: FakeUsers = field(default_factory=FakeUsers)
    secrets: FakeSecrets = field(default_factory=FakeSecrets)

    def dependencies(self) -> Dependencies:
        return Dependencies(
            network=self.network,
            cache=MemoryCache(clock=self.clock),
            database=self.database,
            users=self.users,
            secrets=self.secrets,
        )


@asynccontextmanager
async def sandbox() -> AsyncIterator[Sandbox]:
    """A fresh in-memory SQLite database and task-local test clients for each use."""
    async with Database() as db:
        await db.create_schema()
        box = Sandbox(db)
        with scope(box.dependencies()):
            yield box
            box.network.verify()


@asynccontextmanager
async def api_client(
    app: Any, *, base_url: str = "https://test.invalid"
) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app), base_url=base_url, trust_env=False
        ) as client,
    ):
        yield client
