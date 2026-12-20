"""Portable async storage contracts and adapters."""

from dataclasses import dataclass

from .cache import DiskCache, MemoryCache, RedisCache
from .contracts import (
    CacheService,
    DatabaseStore,
    KeyValueStore,
    NotFound,
    SecureStore,
    StorageError,
)
from .database import Database, Preferences, Records, Transaction, metadata
from .objects import LocalObjects, ObjectStore, S3Objects
from .repositories import Codec, Repository, UnitOfWork, scoped_namespace, unit_of_work
from .secrets import AuthTokens, KeyringStore


@dataclass(frozen=True)
class StorageFacade:
    preferences: KeyValueStore
    database: DatabaseStore
    secure: SecureStore
    cache: CacheService


__all__ = [
    "ObjectStore",
    "LocalObjects",
    "S3Objects",
    "Codec",
    "Repository",
    "UnitOfWork",
    "unit_of_work",
    "scoped_namespace",
    "AuthTokens",
    "CacheService",
    "Database",
    "DatabaseStore",
    "DiskCache",
    "KeyValueStore",
    "KeyringStore",
    "MemoryCache",
    "NotFound",
    "Preferences",
    "Records",
    "RedisCache",
    "SecureStore",
    "StorageError",
    "StorageFacade",
    "Transaction",
    "metadata",
]
