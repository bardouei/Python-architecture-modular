import asyncio
from unittest.mock import AsyncMock

import pytest
from app_dependencies import Dependencies, Settings, current, live, scope
from base_core import ConfigurationError
from domain_core import Email, User
from network_core import NetworkError, NetworkRequest
from storage_core import MemoryCache


async def test_test_defaults_and_repository():
    users = AsyncMock()
    users.get_user.return_value = User("1", "Test", Email("test@example.com"))
    with scope(users=users) as deps:
        assert (await deps.get_user().execute("1")).name == "Test"
        with pytest.raises(NetworkError):
            await deps.network.send(NetworkRequest("/"))
        with pytest.raises(ValueError), scope(cache=MemoryCache()):
            raise ValueError()
        assert current() is deps
    with pytest.raises(ConfigurationError):
        current()


async def test_task_isolation():
    async def run(key):
        with scope(cache=MemoryCache()):
            await current().cache.save("same", key)
            await asyncio.sleep(0)
            return await current().cache.load("same")

    with scope(Dependencies()) as parent:
        assert await asyncio.gather(run(b"a"), run(b"b")) == [b"a", b"b"]
        assert await parent.cache.load("same") is None


async def test_lifecycle(tmp_path):
    with pytest.raises(ConfigurationError):
        Settings(redis_url="redis://example", cache_directory=tmp_path)
    async with live(
        Settings(
            database_url="sqlite:///:memory:",
            cache_directory=tmp_path,
            base_url="https://example.invalid",
        )
    ) as deps:
        assert deps is current()
        await deps.database.create_schema()
        await deps.database.records("demo").save("id", {"foo": 1})
        await deps.cache.save("item", b"ok")
    with pytest.raises(ConfigurationError):
        current()
    with pytest.raises(RuntimeError):
        await deps.network.send(NetworkRequest("/"))


def test_missing_repository():
    with pytest.raises(ConfigurationError):
        Dependencies().get_user()


@pytest.mark.integration
async def test_configured_redis():
    import os
    from uuid import uuid4

    if not (url := os.getenv("MODULAR_TEST_REDIS")):
        pytest.skip("Set MODULAR_TEST_REDIS to a disposable database")
    async with live(Settings(redis_url=url, cache_namespace=uuid4().hex)) as deps:
        await deps.cache.save("key", b"cache", ttl=2)
        assert await deps.cache.load("key") == b"cache"
        await deps.cache.remove("key")
