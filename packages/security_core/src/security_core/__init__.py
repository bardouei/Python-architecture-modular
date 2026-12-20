"""Opaque secrets, rotating authenticated encryption and explicit policy checks."""

import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from storage_core import SecureStore


@dataclass(frozen=True)
class Secret:
    _value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not self._value.strip():
            raise ValueError("Missing or blank secret")

    @classmethod
    def from_env(cls, name: str) -> "Secret":
        return cls(os.getenv(name, ""))

    def reveal(self) -> str:
        return self._value


class Vault:
    """Bind each ciphertext to a service namespace and a key name."""

    def __init__(self, store: SecureStore, namespace: str, keys: Sequence[bytes]):
        if not namespace.strip() or ":" in namespace or not keys:
            raise ValueError("Supply a namespace and at least one key")
        self._store = store
        self._prefix = namespace + ":"
        self._cipher = MultiFernet([Fernet(key) for key in keys])

    def _name(self, key: str) -> str:
        if not key.strip() or "\x00" in key:
            raise ValueError("Invalid key")
        return self._prefix + key

    async def put(self, key: str, secret: Secret) -> None:
        name = self._name(key)
        payload = name.encode() + b"\x00" + secret.reveal().encode()
        await self._store.set(name, self._cipher.encrypt(payload).decode("ascii"))

    async def get(self, key: str, *, ttl: int | None = None) -> Secret:
        name = self._name(key)
        encrypted = await self._store.get(name)
        payload = self._cipher.decrypt(encrypted.encode(), ttl=ttl)
        prefix = name.encode() + b"\x00"
        if not payload.startswith(prefix):
            raise InvalidToken
        return Secret(payload[len(prefix) :].decode())

    async def rotate(self, key: str) -> None:
        name = self._name(key)
        previous = await self._store.get(name)
        await self._store.set(name, self._cipher.rotate(previous.encode()).decode("ascii"))

    async def remove(self, key: str) -> None:
        await self._store.remove(self._name(key))


@dataclass(frozen=True)
class Rule[T]:
    action: str
    permits: bool
    matches: Callable[[T], bool]


class Policy[T]:
    """Deny by default. Any matching denial takes precedence over grants."""

    def __init__(self, rules: Iterable[Rule[T]]):
        self._rules = tuple(rules)

    def allows(self, action: str, context: T) -> bool:
        granted = False
        for rule in self._rules:
            if rule.action == action and rule.matches(context):
                if not rule.permits:
                    return False
                granted = True
        return granted

    def require(self, action: str, context: T) -> None:
        if not self.allows(action, context):
            raise PermissionError("Action denied")
