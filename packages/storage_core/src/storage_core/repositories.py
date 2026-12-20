"""Typed adapters and transaction-scoped units of work."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from .contracts import DatabaseStore, NotFound, validate_key
from .database import Database, Transaction


@dataclass(frozen=True)
class Codec[T]:
    encode: Callable[[T], dict[str, Any]]
    decode: Callable[[dict[str, Any]], T]


@dataclass(frozen=True)
class Repository[T]:
    store: DatabaseStore
    codec: Codec[T]

    async def find(self, key: str) -> T | None:
        try:
            record = await self.store.fetch(key)
        except NotFound:
            return None
        return self.codec.decode(record)

    async def get(self, key: str) -> T:
        return self.codec.decode(await self.store.fetch(key))

    async def save(self, key: str, value: T) -> None:
        await self.store.save(key, self.codec.encode(value))

    async def delete(self, key: str) -> None:
        await self.store.delete(key)


def scoped_namespace(tenant: str, collection: str) -> str:
    validate_key(tenant)
    validate_key(collection)
    namespace = f"scope:{len(tenant)}:{tenant}:{collection}"
    validate_key(namespace, 160)
    return namespace


@dataclass
class UnitOfWork:
    transaction: Transaction
    tenant: str
    _pending: list[Callable[[], Awaitable[None]]] = field(default_factory=list, init=False)

    def repository[T](self, collection: str, codec: Codec[T]) -> Repository[T]:
        return Repository(
            self.transaction.records(scoped_namespace(self.tenant, collection)), codec
        )

    def after_commit(self, handler: Callable[[], Awaitable[None]]) -> None:
        self._pending.append(handler)


@asynccontextmanager
async def unit_of_work(database: Database, tenant: str) -> AsyncIterator[UnitOfWork]:
    """Commit on normal exit. Callbacks run only after the commit has succeeded."""
    validate_key(tenant)
    async with database.transaction() as tx:
        unit = UnitOfWork(tx, tenant)
        yield unit
    for handler in unit._pending:
        await handler()
