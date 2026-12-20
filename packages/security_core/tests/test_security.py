import pytest
from cryptography.fernet import Fernet, InvalidToken
from security_core import Policy, Rule, Secret, Vault
from storage_core import NotFound


async def test_rotation_and_binding(modular_sandbox, monkeypatch):
    store = modular_sandbox.secrets
    old, new = Fernet.generate_key(), Fernet.generate_key()
    monkeypatch.setenv("TEST_APP_SECRET", "private-value")
    secret = Secret.from_env("TEST_APP_SECRET")
    vault = Vault(store, "app", [old])
    await vault.put("token", secret)
    assert secret.reveal() not in repr(secret) and secret.reveal() not in await store.get(
        "app:token"
    )
    await store.set("app:other", await store.get("app:token"))
    with pytest.raises(InvalidToken):
        await vault.get("other")
    await Vault(store, "app", [new, old]).rotate("token")
    assert await Vault(store, "app", [new]).get("token") == secret
    with pytest.raises(InvalidToken):
        await vault.get("token")
    await vault.remove("token")
    with pytest.raises(NotFound):
        await vault.get("token")
    with pytest.raises(ValueError):
        await vault.get("")
    with pytest.raises(ValueError):
        Vault(store, "", [])
    with pytest.raises(ValueError):
        Secret(" ")


def test_deny_overrides():
    policy = Policy(
        [Rule("write", True, lambda user: user > 0), Rule("write", False, lambda user: user == 3)]
    )
    policy.require("write", 2)
    assert not policy.allows("read", 1)
    with pytest.raises(PermissionError):
        policy.require("write", 3)
