# AppDependencies

The `modular-app-dependencies` package composes the four core distributions. It has no FastAPI dependency.

```python
import asyncio
from app_dependencies import Settings, current, live, scope
from storage_core import MemoryCache


async def main():
    async with live(Settings(database_url="sqlite:///:memory:")) as app:
        await app.cache.save("key", b"parent")
        with scope(cache=MemoryCache()):
            assert await current().cache.load("key") is None
        assert await current().cache.load("key") == b"parent"


asyncio.run(main())
```

`live` opens configured resources and closes them in reverse order. Database creation is explicit. Choose Redis by supplying a Redis URL and a unique namespace, or a disk directory, or the default in-memory cache. Install the relevant StorageCore extra in the host.

Use `scope()` for fresh test defaults outside a parent context. Network access fails until a client is provided. Inside a parent scope, overrides inherit unchanged resources and restore prior bindings on exit, including errors. Use `scope(Dependencies())` to start fresh inside an existing scope.

Bindings are task-local. Mutable resources referenced by inherited bindings are shared. Override scoped clients and caches explicitly for separate identities. Wait for child tasks before closing their owner. `scope` borrows injected resources and does not close them. ASGI apps should pass startup resources into a request scope explicitly. See the workspace's catalog example.

## Resource lifetimes and repositories

```python
import asyncio
from contextlib import asynccontextmanager
from app_dependencies import Container, Key, Lifetime

connection = Key("connection")
session = Key("session")


@asynccontextmanager
async def shared(resources):
    yield object()


@asynccontextmanager
async def scoped(resources):
    yield (resources.get(connection), object())


async def main():
    graph = Container()
    graph.register(connection, shared)
    graph.register(session, scoped, lifetime=Lifetime.REQUEST, requires=(connection,))
    async with graph.start() as app:
        async with app.request() as request:
            assert request.get(session)[0] is app.get(connection)


asyncio.run(main())
```

Use the same Key instance for registration and lookup. The container validates dependencies before opening resources, rejects cycles and prevents application providers from capturing request providers. Resources open eagerly in dependency order and close in reverse order, including partial startup failure. Finish all requests before leaving the application context.

StoredUsers implements the DomainCore user repository. StoredPosts handles the sample posts. Both take a StorageCore unit of work so multiple writes can share a transaction and a tenant namespace. They target modular_records only. Service-specific adapters belong in the host.
