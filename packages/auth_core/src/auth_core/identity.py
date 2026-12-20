"""Identity, password verification and explicit authorization rules."""

import asyncio
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError


class AuthenticationError(Exception):
    """The client must authenticate or supply a fresh credential."""


class Forbidden(Exception):
    """An authenticated principal is not allowed to perform this operation."""


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    tenant: str
    roles: frozenset[str]

    def __post_init__(self) -> None:
        if (
            not self.subject.strip()
            or not self.tenant.strip()
            or max(len(self.subject), len(self.tenant)) > 160
        ):
            raise ValueError("Invalid principal")
        if not isinstance(self.roles, frozenset) or any(
            not isinstance(role, str) or not role.strip() for role in self.roles
        ):
            raise ValueError("Invalid roles")


class AccessPolicy:
    def __init__(self, permissions: Mapping[str, set[str] | frozenset[str]]):
        self._permissions = MappingProxyType(
            {role: frozenset(grants) for role, grants in permissions.items()}
        )

    def require(self, principal: Principal, permission: str, *, tenant: str) -> None:
        if tenant != principal.tenant or not any(
            permission in self._permissions.get(role, ()) for role in principal.roles
        ):
            raise Forbidden("Permission denied")


@dataclass(frozen=True, slots=True)
class Account:
    principal: Principal
    password_hash: str = field(repr=False)
    active: bool = True


class Accounts(Protocol):
    async def lookup(self, tenant: str, login: str) -> Account | None: ...


class Passwords:
    """Argon2id via argon2-cffi, with a bounded worker budget per instance."""

    def __init__(self, *, parallel_jobs: int = 2):
        if parallel_jobs < 1:
            raise ValueError("Invalid password worker count")
        self._jobs = asyncio.Semaphore(parallel_jobs)
        self._hasher = PasswordHasher()
        self._dummy: str | None = None
        self._init_lock = asyncio.Lock()

    async def hash(self, password: str) -> str:
        if not password or len(password.encode()) > 1024:
            raise ValueError("Password must contain 1 to 1024 bytes")
        async with self._jobs:
            return await asyncio.to_thread(self._hasher.hash, password)

    def needs_rehash(self, encoded: str) -> bool:
        return self._hasher.check_needs_rehash(encoded)

    async def verify(self, encoded: str, password: str) -> bool:
        if not password or len(password.encode()) > 1024:
            return False
        async with self._jobs:
            try:
                return await asyncio.to_thread(self._hasher.verify, encoded, password)
            except (InvalidHashError, VerificationError):
                return False

    async def authenticate(
        self, accounts: Accounts, tenant: str, login: str, password: str
    ) -> Principal:
        if self._dummy is None:
            async with self._init_lock:
                if self._dummy is None:
                    self._dummy = await self.hash(secrets.token_urlsafe(32))
        account = await accounts.lookup(tenant, login)
        valid = await self.verify(account.password_hash if account else self._dummy, password)
        if account is None or not valid or not account.active or account.principal.tenant != tenant:
            raise AuthenticationError("Invalid credentials")
        return account.principal
