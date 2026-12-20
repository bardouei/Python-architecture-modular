"""Private, tenant-scoped file operations over StorageCore object stores."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from uuid import uuid4

from storage_core import ObjectStore, StorageError


@dataclass(frozen=True)
class File:
    id: str
    name: str
    content_type: str
    size: int
    sha256: str


class Files:
    """Store metadata and bytes as a single object so readers see consistent versions."""

    def __init__(
        self,
        objects: ObjectStore,
        *,
        tenant: str,
        max_bytes: int = 10 * 1024 * 1024,
        allowed: frozenset[str] | None = None,
    ):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", tenant) or max_bytes < 1:
            raise ValueError("Invalid tenant or file limit")
        self._objects = objects
        self._tenant = tenant
        self._max = max_bytes
        self._allowed = allowed

    def _key(self, file_id: str) -> str:
        if not re.fullmatch("[0-9a-f]{32}", file_id):
            raise ValueError("Invalid file ID")
        return f"files/{self._tenant}/{file_id}"

    def _validate(self, name: str, content_type: str, content: bytes) -> None:
        if (
            not name.strip()
            or name in (".", "..")
            or len(name) > 240
            or any(c in "/\\" or not c.isprintable() for c in name)
        ):
            raise ValueError("Invalid display name")
        if not re.fullmatch(r"[\w.+-]{1,96}/[\w.+-]{1,96}", content_type, re.ASCII) or (
            self._allowed is not None and content_type not in self._allowed
        ):
            raise ValueError("Unsupported media type")
        if len(content) > self._max:
            raise ValueError("File exceeds size limit")

    async def upload(self, name: str, content_type: str, content: bytes) -> File:
        self._validate(name, content_type, content)
        file = File(
            uuid4().hex, name, content_type, len(content), hashlib.sha256(content).hexdigest()
        )
        header = json.dumps(asdict(file), separators=(",", ":")).encode()
        await self._objects.put(self._key(file.id), header + b"\n" + content)
        return file

    async def download(self, file_id: str) -> tuple[File, bytes]:
        raw = await self._objects.get(self._key(file_id))
        header, sep, body = raw.partition(b"\n")
        try:
            if not sep or len(header) > 4096:
                raise ValueError
            info = File(**json.loads(header))
            self._validate(info.name, info.content_type, body)
            if (
                info.id != file_id
                or info.size != len(body)
                or info.sha256 != hashlib.sha256(body).hexdigest()
            ):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise StorageError("Invalid file metadata or content") from None
        return info, body

    async def delete(self, file_id: str) -> None:
        await self._objects.delete(self._key(file_id))
