"""Unicode full-text search with local BM25 and Elasticsearch adapters."""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from network_core import NetworkClient, NetworkError, NetworkRequest


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", value):
        raise ValueError("Invalid tenant or document identifier")
    return value


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())


def _query(text: str, limit: int) -> list[str]:
    tokens = _tokens(text)
    if not tokens or not 1 <= limit <= 100 or len(text) > 4096:
        raise ValueError("Invalid search text or result limit")
    return list(dict.fromkeys(tokens))


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    text: str

    def __post_init__(self) -> None:
        _identifier(self.id)
        if not self.title.strip() or not self.text.strip():
            raise ValueError("Expected a title and body")


@dataclass(frozen=True)
class Result:
    document: Document
    score: float


class LocalSearch:
    """One in-memory corpus per tenant."""

    def __init__(self, tenant: str):
        self.tenant = _identifier(tenant)
        self._rows: dict[str, tuple[Document, Counter[str]]] = {}

    async def put(self, document: Document) -> None:
        self._rows[document.id] = (document, Counter(_tokens(document.title + " " + document.text)))

    async def remove(self, identifier: str) -> None:
        self._rows.pop(_identifier(identifier), None)

    async def search(self, text: str, *, limit: int = 10) -> list[Result]:
        terms = _query(text, limit)
        count = len(self._rows)
        if not count:
            return []
        lengths = [words.total() for _, words in self._rows.values()]
        avg = max(1, sum(lengths) / count)
        frequencies = {t: sum(t in words for _, words in self._rows.values()) for t in terms}
        idf = {t: math.log1p((count - n + 0.5) / (n + 0.5)) for t, n in frequencies.items()}
        results = []
        for (doc, words), length in zip(self._rows.values(), lengths, strict=True):
            factor = 1.2 * (0.25 + 0.75 * length / avg)
            score = sum(idf[t] * words[t] * 2.2 / (words[t] + factor) for t in terms)
            if score > 0:
                results.append(Result(doc, score))
        return sorted(results, key=lambda r: (-r.score, r.document.id))[:limit]


class Elasticsearch:
    """Use a tenant keyword field and a compound ID in a dedicated shared index."""

    def __init__(self, client: NetworkClient, index: str, tenant: str):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,95}", index):
            raise ValueError("Invalid index name")
        self._client = client
        self._base = "/" + index
        self._tenant = _identifier(tenant)

    def _path(self, identifier: str) -> str:
        return f"{self._base}/_doc/{self._tenant}:{_identifier(identifier)}"

    async def put(self, document: Document) -> None:
        await self._client.send(
            NetworkRequest.json_request(
                self._path(document.id),
                {
                    "tenant": self._tenant,
                    "id": document.id,
                    "title": document.title,
                    "text": document.text,
                },
                method="PUT",
            )
        )

    async def remove(self, identifier: str) -> None:
        try:
            await self._client.send(NetworkRequest(self._path(identifier), method="DELETE"))
        except NetworkError as error:
            if error.status_code != 404:
                raise

    async def search(self, text: str, *, limit: int = 10) -> list[Result]:
        _query(text, limit)
        query = {
            "size": limit,
            "query": {
                "bool": {
                    "filter": [{"term": {"tenant": self._tenant}}],
                    "must": [{"multi_match": {"query": text, "fields": ["title", "text"]}}],
                }
            },
        }
        response = await self._client.send(
            NetworkRequest.json_request(self._base + "/_search", query)
        )
        body = response.json()
        try:
            if not isinstance(body, dict):
                raise ValueError
            hits = body["hits"]["hits"]
            if not isinstance(hits, list) or len(hits) > limit:
                raise ValueError
            results = []
            for hit in hits:
                row = hit["_source"]
                score = float(hit["_score"])
                if row["tenant"] != self._tenant or not math.isfinite(score):
                    raise ValueError
                results.append(Result(Document(row["id"], row["title"], row["text"]), score))
            return results
        except (KeyError, ValueError, TypeError, AttributeError):
            raise NetworkError("Invalid search response") from None
