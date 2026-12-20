"""Explicit application resources and task-local overrides."""

from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TypedDict, Unpack

from base_core import AppEnvironment, ConfigurationError
from domain_core import GetUserUseCaseImpl, UserRepository
from network_core import HTTPClient, NetworkClient, NetworkError, NetworkRequest, NetworkResponse
from storage_core import CacheService, Database, DiskCache, MemoryCache, RedisCache, SecureStore

from .repositories import StoredPosts, StoredUsers
from .resources import ApplicationResources, Container, Key, Lifetime, Resources


class _UnavailableNetwork:
    async def send(self, request: NetworkRequest) -> NetworkResponse:
        raise NetworkError("No network client installed in this scope")


@dataclass(frozen=True, slots=True)
class Dependencies:
    environment: AppEnvironment = AppEnvironment.DEVELOPMENT
    network: NetworkClient = field(default_factory=_UnavailableNetwork, repr=False)
    cache: CacheService = field(default_factory=MemoryCache, repr=False)
    database: Database | None = field(default=None, repr=False)
    users: UserRepository | None = field(default=None, repr=False)
    secrets: SecureStore | None = field(default=None, repr=False)

    def get_user(self) -> GetUserUseCaseImpl:
        if self.users is None:
            raise ConfigurationError("Missing user repository")
        return GetUserUseCaseImpl(self.users)


class Overrides(TypedDict, total=False):
    environment: AppEnvironment
    network: NetworkClient
    cache: CacheService
    database: Database | None
    users: UserRepository | None
    secrets: SecureStore | None


_current: ContextVar[Dependencies | None] = ContextVar("modular_dependencies", default=None)


def current() -> Dependencies:
    value = _current.get()
    if value is None:
        raise ConfigurationError("No dependency scope. Enter scope() first.")
    return value


@contextmanager
def scope(
    dependencies: Dependencies | None = None, **overrides: Unpack[Overrides]
) -> Iterator[Dependencies]:
    """Inherit the parent or start with fresh test defaults. Injected resources are borrowed."""
    value = replace(dependencies or _current.get() or Dependencies(), **overrides)
    token = _current.set(value)
    try:
        yield value
    finally:
        _current.reset(token)


@dataclass(frozen=True, slots=True)
class Settings:
    environment: AppEnvironment = field(default_factory=AppEnvironment.from_env)
    base_url: str | None = field(default=None, repr=False)
    database_url: str | None = field(default=None, repr=False)
    redis_url: str | None = field(default=None, repr=False)
    cache_namespace: str = "default"
    cache_directory: Path | None = None

    def __post_init__(self) -> None:
        if self.redis_url and self.cache_directory:
            raise ConfigurationError("Select one cache backend")


@asynccontextmanager
async def live(settings: Settings) -> AsyncIterator[Dependencies]:
    """Own and close only resources created here. Schema changes are always explicit."""
    async with AsyncExitStack() as stack:
        network: NetworkClient = _UnavailableNetwork()
        if settings.base_url:
            network = await stack.enter_async_context(HTTPClient(settings.base_url))
        db = None
        if settings.database_url:
            db = await stack.enter_async_context(Database(settings.database_url))
        cache: CacheService
        if settings.redis_url:
            redis = RedisCache(settings.redis_url, namespace=settings.cache_namespace)
            stack.push_async_callback(redis.aclose)
            cache = redis
        elif settings.cache_directory:
            cache = DiskCache(settings.cache_directory)
        else:
            cache = MemoryCache()
        with scope(Dependencies(settings.environment, network, cache, db)) as dependencies:
            yield dependencies


__all__ = [
    "Container",
    "Lifetime",
    "Key",
    "Resources",
    "ApplicationResources",
    "StoredUsers",
    "StoredPosts",
    "Dependencies",
    "Settings",
    "current",
    "live",
    "scope",
]
