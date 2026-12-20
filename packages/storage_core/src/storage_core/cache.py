import asyncio
import math
import os
import struct
import time
from collections import OrderedDict
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from .contracts import validate_key

if TYPE_CHECKING:
    pass


def _expiry(ttl: float | None, clock: Callable[[], float]) -> float:
    if ttl is None:
        return math.inf
    if not math.isfinite(ttl) or ttl <= 0:
        raise ValueError("TTL must be a positive number of seconds")
    return clock() + ttl


class MemoryCache:
    """Bounded LRU for one event loop."""

    def __init__(self, capacity: int = 512, *, clock: Callable[[], float] = time.monotonic):
        if capacity < 1:
            raise ValueError("Cache capacity must be positive")
        self._capacity = capacity
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, bytes]] = OrderedDict()

    async def load(self, key: str) -> bytes | None:
        validate_key(key)
        entry = self._items.get(key)
        if entry is None:
            return None
        if entry[0] <= self._clock():
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return entry[1]

    async def save(self, key: str, value: bytes, ttl: float | None = None) -> None:
        validate_key(key)
        self._items[key] = (_expiry(ttl, self._clock), value)
        self._items.move_to_end(key)
        if len(self._items) > self._capacity:
            self._items.popitem(last=False)

    async def remove(self, key: str) -> None:
        validate_key(key)
        self._items.pop(key, None)


class DiskCache:
    def __init__(self, directory: Path, *, clock: Callable[[], float] = time.time):
        self._directory = directory
        self._clock = clock

    def _path(self, key: str) -> Path:
        validate_key(key)
        return self._directory / (sha256(key.encode()).hexdigest() + ".cache")

    def _read(self, path: Path) -> bytes | None:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        if len(data) < 8 or not struct.unpack("!d", data[:8])[0] > self._clock():
            return None
        return data[8:]

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temp = Path(file.name)
        try:
            temp.write_bytes(data)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    async def load(self, key: str) -> bytes | None:
        return await asyncio.to_thread(self._read, self._path(key))

    async def save(self, key: str, value: bytes, ttl: float | None = None) -> None:
        header = struct.pack("!d", _expiry(ttl, self._clock))
        await asyncio.to_thread(self._write, self._path(key), header + value)

    async def remove(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)


class RedisCache:
    def __init__(self, url: str, *, namespace: str):
        from redis.asyncio import Redis

        validate_key(namespace, 160)
        self._prefix = f"modular:{len(namespace)}:{namespace}:"
        self._client: Redis = Redis.from_url(url, decode_responses=False)

    def _key(self, key: str) -> str:
        validate_key(key)
        return self._prefix + key

    async def load(self, key: str) -> bytes | None:
        value = await self._client.get(self._key(key))
        return value.encode() if isinstance(value, str) else value

    async def save(self, key: str, value: bytes, ttl: float | None = None) -> None:
        _expiry(ttl, time.monotonic)
        await self._client.set(
            self._key(key), value, px=None if ttl is None else math.ceil(ttl * 1000)
        )

    async def remove(self, key: str) -> None:
        await self._client.delete(self._key(key))

    async def aclose(self) -> None:
        await self._client.aclose()
