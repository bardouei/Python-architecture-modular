import asyncio
from contextlib import asynccontextmanager

import pytest
from app_dependencies import Container, Key, Lifetime, StoredPosts, StoredUsers
from base_core import ConfigurationError
from domain_core import EntityPost, UserNotFound
from storage_core import unit_of_work


async def test_resources():
    events = []
    db = Key("database")
    session = Key("session")

    @asynccontextmanager
    async def database(resources):
        events.append("start")
        try:
            yield object()
        finally:
            events.append("stop")

    @asynccontextmanager
    async def request(resources):
        events.append("request")
        try:
            yield resources.get(db), object()
        finally:
            events.append("close")

    graph = Container()
    graph.register(session, request, lifetime=Lifetime.REQUEST, requires=(db,))
    graph.register(db, database)
    with pytest.raises(ConfigurationError):
        graph.register(db, database)
    async with graph.start() as services:

        async def run():
            async with services.request() as ctx:
                await asyncio.sleep(0)
                return ctx.get(session)

        a, b = await asyncio.gather(run(), run())
        assert a[0] is b[0] is services.get(db)
        assert a[1] is not b[1]
    assert events == ["start", "request", "request", "close", "close", "stop"]
    with pytest.raises(ConfigurationError):
        services.get(db)


async def test_invalid_graph_and_startup_cleanup():
    a, b = Key("a"), Key("b")
    log = []

    @asynccontextmanager
    async def provider(resources):
        try:
            if log:
                raise RuntimeError("unavailable")
            log.append("enter")
            yield 1
        finally:
            log.append("exit")

    graph = Container()
    graph.register(a, provider, requires=(b,))
    with pytest.raises(ConfigurationError):
        async with graph.start():
            pytest.fail()
    graph.register(b, provider, requires=(a,))
    with pytest.raises(ConfigurationError):
        async with graph.start():
            pytest.fail()
    graph = Container()
    graph.register(a, provider, lifetime=Lifetime.REQUEST)
    graph.register(b, provider, requires=(a,))
    with pytest.raises(ConfigurationError):
        async with graph.start():
            pytest.fail()
    graph = Container()
    graph.register(a, provider)
    graph.register(b, provider, requires=(a,))
    with pytest.raises(RuntimeError):
        async with graph.start():
            pytest.fail()
    assert log == ["enter", "exit", "exit"]


async def test_aggregate_repositories(modular_sandbox, modular_users):
    db = modular_sandbox.database
    user = modular_users.one()
    post = EntityPost(1, "title", "content")
    delivered = []

    async def send():
        delivered.append("committed")

    with pytest.raises(RuntimeError):
        async with unit_of_work(db, "tenant") as uow:
            await StoredUsers(uow).save(user)
            uow.after_commit(send)
            raise RuntimeError()
    assert not delivered
    async with unit_of_work(db, "tenant") as uow:
        with pytest.raises(UserNotFound):
            await StoredUsers(uow).get_user(user.id)
        await StoredUsers(uow).save(user)
        await StoredPosts(uow).save(post)
        uow.after_commit(send)
    assert delivered == ["committed"]
    async with unit_of_work(db, "other") as uow:
        with pytest.raises(UserNotFound):
            await StoredUsers(uow).get_user(user.id)
    async with unit_of_work(db, "tenant") as uow:
        assert (
            await StoredUsers(uow).get_user(user.id) == user
            and await StoredPosts(uow).get(post.id) == post
        )
        await StoredUsers(uow).delete(user.id)
        await StoredPosts(uow).delete(post.id)


async def test_closed_app_rejects_new_scopes():
    async with Container().start() as app:
        pass
    with pytest.raises(ConfigurationError):
        async with app.request():
            pytest.fail()
