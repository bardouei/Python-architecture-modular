"""Namespaced JSON records. A transaction owns exactly one connection."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
from typing import Any

from sqlalchemy import JSON, Column, MetaData, String, Table, delete, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import StaticPool

from .contracts import NotFound, StorageError, validate_key

metadata = MetaData()
records_table = Table(
    "modular_records",
    metadata,
    Column("namespace", String(160), primary_key=True),
    Column("record_id", String(256), primary_key=True),
    Column("payload", JSON().with_variant(JSONB(), "postgresql"), nullable=False),
)


def _serialize(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class Database:
    """One per application. Use explicit migrations for deployed services."""

    def __init__(self, url: str = "sqlite+aiosqlite:///:memory:") -> None:
        parsed = make_url(url)
        drivers = {
            "sqlite": "sqlite+aiosqlite",
            "postgresql": "postgresql+asyncpg",
            "postgres": "postgresql+asyncpg",
        }
        driver = drivers.get(parsed.drivername, parsed.drivername)
        if driver not in drivers.values():
            raise ValueError("Expected SQLite or PostgreSQL")
        self.engine = create_async_engine(
            parsed.set(drivername=driver),
            pool_pre_ping=True,
            hide_parameters=True,
            json_serializer=_serialize,
        )
        self._active: ContextVar[Transaction | None] = ContextVar(
            "active_transaction", default=None
        )
        # Transactions on a single in-memory SQLite connection must not overlap.
        self._guard = asyncio.Lock() if isinstance(self.engine.pool, StaticPool) else None

    async def create_schema(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["Transaction"]:
        if self._active.get() is not None:
            raise StorageError("Nested transactions are unsupported. Reuse the open transaction.")
        async with self._guard if self._guard is not None else nullcontext():
            async with self.engine.begin() as conn:
                tx = Transaction(conn)
                token = self._active.set(tx)
                try:
                    yield tx
                finally:
                    self._active.reset(token)

    def records(self, namespace: str) -> "Records":
        return Records(self, namespace)

    async def aclose(self) -> None:
        await self.engine.dispose()

    async def __aenter__(self) -> "Database":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()


class Transaction:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection
        self._task = asyncio.current_task()

    @property
    def connection(self) -> AsyncConnection:
        if self._connection.closed or self._task is not asyncio.current_task():
            raise StorageError("A transaction is only valid inside its owning task and scope")
        return self._connection

    def records(self, namespace: str) -> "Records":
        return Records(self, namespace)


class Records:
    def __init__(self, owner: Database | Transaction, namespace: str) -> None:
        validate_key(namespace, 160)
        self._owner = owner
        self._namespace = namespace

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        if isinstance(self._owner, Transaction):
            yield self._owner.connection
        elif (active := self._owner._active.get()) is not None:
            yield active.connection
        else:
            async with self._owner.transaction() as tx:
                yield tx.connection

    async def save(self, record_id: str, payload: dict[str, Any]) -> None:
        validate_key(record_id)
        if not isinstance(payload, dict):
            raise TypeError("Record must be a JSON object")
        async with self._connection() as conn:
            stmt = (
                pg_insert(records_table)
                if conn.dialect.name == "postgresql"
                else sqlite_insert(records_table)
            )
            stmt = stmt.values(namespace=self._namespace, record_id=record_id, payload=payload)
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["namespace", "record_id"],
                    set_={"payload": stmt.excluded.payload},
                )
            )

    async def fetch(self, record_id: str) -> dict[str, Any]:
        validate_key(record_id)
        c = records_table.c
        async with self._connection() as conn:
            payload = await conn.scalar(
                select(c.payload).where(c.namespace == self._namespace, c.record_id == record_id)
            )
        if not isinstance(payload, dict):
            raise NotFound("Record does not exist")
        return payload

    async def delete(self, record_id: str) -> None:
        validate_key(record_id)
        c = records_table.c
        async with self._connection() as conn:
            await conn.execute(
                delete(records_table).where(
                    c.namespace == self._namespace, c.record_id == record_id
                )
            )


class Preferences:
    """Preferences use their own record namespace. Values must be JSON serializable."""

    def __init__(self, records: Records) -> None:
        self._records = records

    async def set(self, key: str, value: object) -> None:
        await self._records.save(key, {"value": value})

    async def get[T](self, key: str, expected: type[T]) -> T:
        value = (await self._records.fetch(key))["value"]
        if type(value) is not expected:
            raise TypeError("Preference type mismatch")
        return value

    async def remove(self, key: str) -> None:
        await self._records.delete(key)
