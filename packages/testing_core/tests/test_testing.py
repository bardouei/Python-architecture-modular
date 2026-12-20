import pytest
from app_dependencies import current
from network_core import NetworkError, NetworkRequest
from storage_core import NotFound
from testing_core import FakeUsers, sandbox


async def test_fixtures(modular_users, modular_sandbox, modular_clock):
    users = modular_users.many(2)
    assert users[0] != users[1]
    with pytest.raises(ValueError):
        modular_users.many(-1)
    modular_sandbox.users.rows["1"] = users[0]
    assert await current().get_user().execute("1") == users[0]
    with pytest.raises(ValueError):
        await FakeUsers().get_user("missing")
    secret = current().secrets
    await secret.set("name", "ok")
    assert await secret.get("name") == "ok"
    await secret.remove("name")
    with pytest.raises(NotFound):
        await secret.get("name")
    await modular_clock.sleep(4)
    assert modular_clock() == 4
    with pytest.raises(ValueError):
        modular_clock.advance(-1)


async def test_expectations():
    request = NetworkRequest("/demo")
    async with sandbox() as box:
        box.network.expect_json(request, {"ok": 1})
        assert (await current().network.send(request)).json() == {"ok": 1}
        box.network.expect(request, NetworkError("failure"))
        with pytest.raises(NetworkError):
            await current().network.send(request)
        with pytest.raises(AssertionError):
            await current().network.send(request)
    with pytest.raises(AssertionError):
        async with sandbox() as box:
            box.network.expect_json(request, {})
