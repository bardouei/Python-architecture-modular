# StorageCore

`modular-storage-core` uses SQLAlchemy Core with async SQLite by default. Optional extras are `postgres` (asyncpg), `redis` and `keyring`. SQLite and PostgreSQL use the same record contract.

```python
import asyncio
from storage_core import Database, Preferences


async def main():
    async with Database() as db:
        await db.create_schema()
        prefs = Preferences(db.records("settings"))
        async with db.transaction() as tx:
            await tx.records("orders").save("42", {"state": "new"})
            await prefs.set("notifications", True)
        assert await prefs.get("notifications", bool) is True
        assert (await db.records("orders").fetch("42"))["state"] == "new"


asyncio.run(main())
```

Pass a URL such as `sqlite:///example.db` or read a PostgreSQL URL from the application's environment. The default database lasts for one in-memory session. Installation performs no DDL. For a fresh test database call `create_schema()`. For a deployed service own your migrations. The workspace includes a standalone Alembic example.

- Records are upserted into `modular_records` by namespace and ID. Provide JSON objects with string keys and finite numbers. PostgreSQL uses JSONB. A missing record raises `NotFound`. Delete is idempotent. For an existing schema use a feature repository with SQLAlchemy statements via `tx.connection`.
- One task owns each transaction. An exception rolls back writes, including calls to existing `db.records(...)` handles within that task. Nested transactions and cross-task access to an active transaction are rejected.
- Use separate namespaces for distinct data types and account scopes. Namespaces separate keys. The service remains responsible for authorization.
- MemoryCache, DiskCache and RedisCache share async `load`, `save` and `remove`. Values are bytes, misses return None and TTL is in seconds. Use a dedicated private directory for disk cache. Expired entries can remain on disk until replaced or removed. Call `aclose()` on a RedisCache you create.
- Use `AuthTokens(KeyringStore("service"), "account")` for native credential storage. KeyringStore requires a supported OS backend. For a headless server provide a SecureStore implementation backed by your secret manager. Keep secrets out of the caches.

## Typed repositories, unit of work and objects

```python
import asyncio
from storage_core import Codec, Database, unit_of_work


async def main():
    codec = Codec(lambda value: {"value": value}, lambda row: row["value"])
    async with Database() as db:
        await db.create_schema()
        async with unit_of_work(db, "organization-1") as work:
            records = work.repository("counts", codec)
            await records.save("reports", 3)
        async with unit_of_work(db, "organization-2") as work:
            assert await work.repository("counts", codec).find("reports") is None


asyncio.run(main())
```

The caller supplies the authorized tenant. A successful exit commits the unit and then awaits registered after_commit callbacks in order. A failed callback cannot undo a completed transaction. Objects, cache writes and network calls do not participate in SQL transactions.

`LocalObjects(private_path)` and `S3Objects(client, bucket, prefix="org-1")` implement async put, get and delete for byte payloads, with a default 20 MiB limit. For S3 or MinIO, install the s3 extra and inject a boto3 S3 client configured by your application. The host owns the client, access controls, encryption settings and access credentials. Local objects use opaque file names and atomic replacement. Keep the directory private and separate from any web root.
