import asyncio
import os
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from storage_core import (
    AuthTokens,
    Database,
    DiskCache,
    MemoryCache,
    NotFound,
    Preferences,
    RedisCache,
    SecureStore,
)


async def exercise_records(db):
    await db.create_schema()
    ns = uuid4().hex
    first = db.records(ns)
    other = db.records(ns + "b")
    await first.save("id", {"text": "Hello", "x": [True, 3]})
    assert (await first.fetch("id"))["text"] == "Hello"
    with pytest.raises(NotFound):
        await other.fetch("id")
    await first.save("id", {"n": 1})
    with pytest.raises(RuntimeError):
        async with db.transaction() as tx:
            await tx.records(ns).delete("id")
            await tx.records(ns + "b").save("id", {"n": 2})
            raise RuntimeError("abort")
    assert await first.fetch("id") == {"n": 1}
    with pytest.raises(NotFound):
        await other.fetch("id")
    async with db.transaction() as tx:
        await tx.records(ns).delete("id")
        await tx.records(ns + "b").save("id", {"n": 3})
    assert await other.fetch("id") == {"n": 3}
    await other.delete("id")
    await first.delete("id")
    with pytest.raises(NotFound):
        await first.fetch("id")
    with pytest.raises(ValueError):
        await first.fetch(" ")


async def test_sqlite():
    async with Database() as db:
        await exercise_records(db)
        await asyncio.gather(*(db.records("orders").save(str(i), {"id": i}) for i in range(10)))
        assert await db.records("orders").fetch("5") == {"id": 5}


async def test_preferences_persist(tmp_path):
    url = f"sqlite:///{tmp_path / 'local.db'}"
    async with Database(url) as db:
        await db.create_schema()
        prefs = Preferences(db.records("settings"))
        await prefs.set("dark", True)
        with pytest.raises(TypeError):
            await prefs.get("dark", int)
        await prefs.set("dark", 1)
    async with Database(url) as db:
        prefs = Preferences(db.records("settings"))
        assert await prefs.get("dark", int) == 1
        await prefs.remove("dark")
        with pytest.raises(NotFound):
            await prefs.get("dark", int)


@pytest.mark.parametrize("kind", ["disk", "memory"])
async def test_cache(kind, tmp_path):
    now = 100.0

    def clock():
        return now

    cache = (
        MemoryCache(clock=clock) if kind == "memory" else DiskCache(tmp_path / "data", clock=clock)
    )
    key = "../outside"
    await cache.save(key, b"blob", ttl=2)
    assert await cache.load(key) == b"blob"
    assert not (tmp_path / "outside").exists()
    now += 2
    assert await cache.load(key) is None
    await cache.save(key, b"")
    assert await cache.load(key) == b""
    await cache.remove(key)
    await cache.remove(key)
    assert await cache.load(key) is None
    with pytest.raises(ValueError):
        await cache.save("x", b"bad", ttl=-1)


async def test_lru():
    cache = MemoryCache(2)
    await cache.save("a", b"1")
    await cache.save("b", b"2")
    await cache.load("a")
    await cache.save("c", b"3")
    assert await cache.load("b") is None


async def test_auth_tokens():
    secret = AsyncMock(spec=SecureStore)
    tokens = AuthTokens(secret, "test")
    await tokens.save("fixture")
    secret.set.assert_awaited_once_with("test", "fixture")
    secret.get.return_value = "fixture"
    assert await tokens.load() == "fixture"
    await tokens.clear()
    secret.remove.assert_awaited_once_with("test")
    with pytest.raises(ValueError):
        await tokens.save("  ")


@pytest.mark.integration
async def test_postgres():
    if not (url := os.getenv("MODULAR_TEST_POSTGRES")):
        pytest.skip("Set MODULAR_TEST_POSTGRES to a disposable database")
    async with Database(url) as db:
        await exercise_records(db)


@pytest.mark.integration
async def test_redis():
    if not (url := os.getenv("MODULAR_TEST_REDIS")):
        pytest.skip("Set MODULAR_TEST_REDIS to a disposable database")
    first = RedisCache(url, namespace=uuid4().hex)
    second = RedisCache(url, namespace=uuid4().hex)
    try:
        await first.save("one", b"data", ttl=10)
        assert await first.load("one") == b"data"
        assert await second.load("one") is None
        await first.remove("one")
        assert await first.load("one") is None
        await first.save("short", b"data", ttl=0.02)
        await asyncio.sleep(0.075)
        assert await first.load("short") is None
    finally:
        await first.aclose()
        await second.aclose()


async def test_keyring_adapter_uses_explicit_backend(monkeypatch):
    import keyring
    from storage_core import KeyringStore, StorageError

    monkeypatch.setattr(keyring, "get_keyring", lambda: object())
    with pytest.raises(StorageError):
        KeyringStore("unavailable")

    class NativeFixture:
        __module__ = "keyring.backends.macOS"
        values = {}

        def set_password(self, service, key, value):
            self.values[service, key] = value

        def get_password(self, service, key):
            return self.values.get((service, key))

        def delete_password(self, service, key):
            del self.values[service, key]

    monkeypatch.setattr(keyring, "get_keyring", NativeFixture)
    store = KeyringStore("fixture")
    await store.set("key", "fixture")
    assert await store.get("key") == "fixture"
    await store.remove("key")
    with pytest.raises(NotFound):
        await store.get("key")


async def test_bound_transactions_and_implicit_reuse():
    from storage_core import StorageError

    async with Database() as db:
        await db.create_schema()
        store = db.records("prefs")
        with pytest.raises(RuntimeError):
            async with db.transaction() as tx:
                await store.save("a", {"value": True})
                assert await tx.records("prefs").fetch("a") == {"value": True}
                with pytest.raises(StorageError):
                    async with db.transaction():
                        pytest.fail("unexpected nesting")
                with pytest.raises(StorageError):
                    await asyncio.create_task(store.fetch("a"))
                raise RuntimeError("abort")
        with pytest.raises(NotFound):
            await store.fetch("a")
        with pytest.raises(StorageError):
            await tx.records("prefs").fetch("a")


async def test_configuration_and_record_validation():
    with pytest.raises(ValueError):
        Database("unsupported://")
    with pytest.raises(ValueError):
        MemoryCache(0)
    async with Database() as db:
        with pytest.raises(TypeError):
            await db.records("items").save("id", [1, 2])
