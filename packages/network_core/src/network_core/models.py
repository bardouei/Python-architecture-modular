import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from base_core import CoreError


class NetworkError(CoreError):
    def __init__(
        self, message: str, *, status_code: int | None = None, retry_after: float | None = None
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class NetworkRequest:
    path: str = field(repr=False)
    method: str = "GET"
    query: Mapping[str, str] = field(default_factory=dict, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    content: bytes | None = field(default=None, repr=False)
    timeout: float | None = None
    cache_public: bool = False

    @classmethod
    def json_request(
        cls,
        path: str,
        data: object,
        *,
        method: str = "POST",
        headers: Mapping[str, str] | None = None,
    ) -> "NetworkRequest":
        return cls(
            path,
            method,
            headers={"content-type": "application/json", **(headers or {})},
            content=json.dumps(data, allow_nan=False, ensure_ascii=False).encode(),
        )


@dataclass(frozen=True, slots=True)
class NetworkResponse:
    status_code: int
    data: bytes = field(repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)

    def json(self) -> object:
        try:
            return json.loads(self.data)
        except (ValueError, UnicodeError) as error:
            raise NetworkError("Invalid JSON response") from error

    def decode[T](self, decoder: Callable[[object], T]) -> T:
        return decoder(self.json())


class NetworkClient(Protocol):
    async def send(self, request: NetworkRequest) -> NetworkResponse: ...


class TokenProvider(Protocol):
    async def token(self) -> str: ...
    async def refresh(self) -> None:
        """Replace the current token or raise an error."""
        ...
