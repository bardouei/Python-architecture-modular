"""Private object storage for bounded payloads, with file and S3-compatible adapters."""

import asyncio
import os
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Protocol

from .contracts import NotFound, StorageError, validate_key


class ObjectStore(Protocol):
    async def put(self, key: str, content: bytes) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def delete(self, key: str) -> None: ...


def _key(key: str) -> str:
    validate_key(key)
    if "\\" in key or any(part in {"", ".", ".."} for part in key.split("/")):
        raise ValueError("Invalid object key")
    return key


def _check(content: bytes, limit: int) -> bytes:
    if len(content) > limit:
        raise StorageError("Object exceeds the configured byte limit")
    return content


class LocalObjects:
    """Map logical keys to opaque file names under one private directory."""

    def __init__(self, root: Path, *, max_bytes: int = 20 * 1024 * 1024):
        if max_bytes < 1:
            raise ValueError("Invalid byte limit")
        self.root = root.resolve()
        self.limit = max_bytes

    def _path(self, key: str) -> Path:
        return self.root / (sha256(_key(key).encode()).hexdigest() + ".blob")

    def _put(self, path: Path, content: bytes) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.root, delete=False) as file:
            tmp = Path(file.name)
            try:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)

    def _get(self, path: Path) -> bytes:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as file:
                return _check(file.read(self.limit + 1), self.limit)
        except FileNotFoundError as e:
            raise NotFound("Missing object") from e

    async def put(self, key: str, content: bytes) -> None:
        await asyncio.to_thread(self._put, self._path(key), _check(content, self.limit))

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._get, self._path(key))

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)


class S3Objects:
    """Borrow a configured boto3 S3 client. The application owns credentials and lifecycle."""

    def __init__(
        self, client: Any, bucket: str, *, prefix: str = "", max_bytes: int = 20 * 1024 * 1024
    ):
        validate_key(bucket)
        if max_bytes < 1:
            raise ValueError("Invalid byte limit")
        self.client = client
        self.bucket = bucket
        self.prefix = (_key(prefix.rstrip("/")) + "/") if prefix else ""
        self.limit = max_bytes

    def _params(self, key: str) -> dict[str, str]:
        return {"Bucket": self.bucket, "Key": self.prefix + _key(key)}

    async def put(self, key: str, content: bytes) -> None:
        await asyncio.to_thread(
            self.client.put_object, **self._params(key), Body=_check(content, self.limit)
        )

    def _get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            result = self.client.get_object(**self._params(key))
        except ClientError as error:
            if error.response["Error"]["Code"] in {"NoSuchKey", "404", "NotFound"}:
                raise NotFound("Missing object") from error
            raise
        body = result["Body"]
        try:
            return _check(body.read(self.limit + 1), self.limit)
        finally:
            body.close()

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._get, key)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, **self._params(key))
