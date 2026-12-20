import pytest
from auth_core import AccessPolicy, Forbidden, Principal
from tenant_core import Directory


async def test_membership_revocation(modular_sandbox):
    db = modular_sandbox.database
    directory = Directory(db, {"reader", "editor"})
    await directory.initialize()
    await directory.provision("one", "Example", "alpha")
    await directory.provision("two", "Example", "beta")
    owner = Principal("alpha", "one", frozenset())
    user = Principal("beta", "one", frozenset({"owner"}))
    policy = AccessPolicy({"owner": {"write"}, "editor": {"write"}, "reader": {"read"}})
    await directory.membership(owner, "beta", "reader")
    assert await directory.roster(owner) == {"alpha": "owner", "beta": "reader"}
    assert (await directory.authorize(user, "one", policy, "read")).roles == {"reader"}
    with pytest.raises(Forbidden):
        await directory.authorize(user, "one", policy, "write")
    with pytest.raises(Forbidden):
        await directory.authorize(user, "two", policy, "write")
    with pytest.raises(Forbidden):
        await directory.roster(user)
    await directory.membership(owner, "beta", "editor")
    await directory.authorize(user, "one", policy, "write")
    await directory.set_active("one", False)
    with pytest.raises(Forbidden):
        await directory.authorize(user, "one", policy, "write")
    await directory.set_active("one", True)
    await directory.membership(owner, "beta", None)
    with pytest.raises(Forbidden):
        await directory.authorize(user, "one", policy, "write")
    with pytest.raises(ValueError):
        await directory.membership(owner, "alpha", None)
    with pytest.raises(ValueError):
        Directory(db, {"owner"})
    with pytest.raises(ValueError):
        Directory(db, {""})
    with pytest.raises(KeyError):
        await directory.set_active("none", True)
