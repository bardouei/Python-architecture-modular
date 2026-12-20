import asyncio
from dataclasses import dataclass

from .contracts import NotFound, SecureStore, StorageError, validate_key


class KeyringStore:
    """Native OS keychains only. Never fall back to a file or test backend."""

    def __init__(self, service: str) -> None:
        import keyring

        validate_key(service)
        self._service = service
        self._backend = keyring.get_keyring()
        if type(self._backend).__module__ not in {
            "keyring.backends.macOS",
            "keyring.backends.Windows",
            "keyring.backends.SecretService",
        }:
            raise StorageError("Select a native keyring backend or inject a SecureStore")

    async def set(self, key: str, value: str) -> None:
        validate_key(key)
        await asyncio.to_thread(self._backend.set_password, self._service, key, value)

    async def get(self, key: str) -> str:
        validate_key(key)
        value = await asyncio.to_thread(self._backend.get_password, self._service, key)
        if value is None:
            raise NotFound("Credential not found")
        return value

    async def remove(self, key: str) -> None:
        validate_key(key)
        await asyncio.to_thread(self._backend.delete_password, self._service, key)


@dataclass(frozen=True)
class AuthTokens:
    store: SecureStore
    key: str

    async def save(self, token: str) -> None:
        if not token.strip():
            raise ValueError("Empty token")
        await self.store.set(self.key, token)

    async def load(self) -> str:
        return await self.store.get(self.key)

    async def clear(self) -> None:
        await self.store.remove(self.key)
