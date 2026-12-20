"""Async interfaces and adapters for compatible chat and embedding endpoints."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from network_core import NetworkClient, NetworkError, NetworkRequest


class ProviderError(Exception):
    """The provider failed or returned data outside the expected contract."""


class UnknownTerms(ValueError):
    """The local model cannot represent this input."""


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str = field(repr=False)

    def __post_init__(self) -> None:
        if self.role not in ("system", "user", "assistant") or not self.content.strip():
            raise ValueError("Invalid message")


class Chat(Protocol):
    async def complete(self, messages: Sequence[Message]) -> str: ...


class Embedder(Protocol):
    @property
    def model(self) -> str: ...
    @property
    def dimension(self) -> int: ...
    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


async def _call(client: NetworkClient, path: str, payload: object) -> object:
    try:
        response = await client.send(NetworkRequest.json_request(path, payload))
        if response.status_code != 200:
            raise ProviderError("Provider request failed")
        return response.json()
    except NetworkError:
        raise ProviderError("Provider request failed") from None


@dataclass(frozen=True)
class RemoteChat:
    """Supply a trusted, authenticated NetworkCore client. No automatic POST retries."""

    client: NetworkClient = field(repr=False)
    model: str
    path: str = "/v1/chat/completions"

    async def complete(self, messages: Sequence[Message]) -> str:
        if not self.model.strip() or not messages:
            raise ValueError("Expected a model and messages")
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        body = await _call(self.client, self.path, payload)
        if isinstance(body, dict):
            try:
                content = body["choices"][0]["message"]["content"]
                if isinstance(content, str) and content.strip():
                    return content.strip()
            except (TypeError, KeyError, IndexError):
                pass
        raise ProviderError("Invalid chat response")


@dataclass(frozen=True)
class RemoteEmbeddings:
    client: NetworkClient = field(repr=False)
    model: str
    dimension: int
    path: str = "/v1/embeddings"

    def __post_init__(self) -> None:
        if not self.model.strip() or not 1 <= self.dimension <= 16384:
            raise ValueError("Invalid embedding model")

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if isinstance(texts, str) or not texts or any(not t.strip() for t in texts):
            raise ValueError("Supply nonempty texts")
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 32):
            batch = list(texts[start : start + 32])
            body = await _call(self.client, self.path, {"model": self.model, "input": batch})
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, list) or len(data) != len(batch):
                raise ProviderError("Wrong number of embeddings")
            ordered: dict[int, list[float]] = {}
            for item in data:
                if not isinstance(item, dict):
                    raise ProviderError("Invalid embedding response")
                idx, values = item.get("index"), item.get("embedding")
                if (
                    type(idx) is not int
                    or not 0 <= idx < len(batch)
                    or idx in ordered
                    or not isinstance(values, list)
                    or len(values) != self.dimension
                    or any(type(v) not in (int, float) or not -1e100 <= v <= 1e100 for v in values)
                    or not math.hypot(*values)
                ):
                    raise ProviderError("Invalid embedding values or index")
                ordered[idx] = [float(v) for v in values]
            vectors.extend(ordered[i] for i in range(len(batch)))
        return vectors
