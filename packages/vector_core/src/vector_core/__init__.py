"""Exact cosine retrieval with a portable SQLite and PostgreSQL schema."""

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from storage_core import Database

metadata = sa.MetaData()


def _key_columns() -> list[sa.Column[str]]:
    return [
        sa.Column(k, sa.String(128), primary_key=True)
        for k in ("tenant", "collection", "model", "source")
    ]


sources = sa.Table(
    "modular_vector_sources",
    metadata,
    *_key_columns(),
    sa.Column("dimension", sa.Integer, nullable=False),
)
chunks = sa.Table(
    "modular_vector_chunks",
    metadata,
    *_key_columns(),
    sa.Column("position", sa.Integer, primary_key=True),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("embedding", sa.JSON, nullable=False),
    sa.Column("tags", sa.JSON, nullable=False),
    sa.ForeignKeyConstraint(
        ["tenant", "collection", "model", "source"],
        [sources.c.tenant, sources.c.collection, sources.c.model, sources.c.source],
    ),
)


async def create_vector_schema(db: Database) -> None:
    async with db.engine.begin() as conn:
        await conn.run_sync(metadata.create_all)


@dataclass(frozen=True)
class Chunk:
    text: str
    embedding: Sequence[float] = field(repr=False)
    tags: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Hit:
    source: str
    position: int
    score: float
    text: str
    tags: Mapping[str, str]


def _identifier(value: str) -> str:
    if not value.strip() or len(value) > 128 or "\x00" in value:
        raise ValueError("Invalid vector namespace or source")
    return value


def _tags(tags: Mapping[str, str]) -> dict[str, str]:
    if len(tags) > 64 or any(
        not isinstance(s, str) or not s.strip() or len(s) > 256 or "\x00" in s
        for pair in tags.items()
        for s in pair
    ):
        raise ValueError("Invalid vector tags")
    return dict(tags)


def _unit(values: Sequence[float], dimension: int) -> list[float]:
    if len(values) != dimension or any(
        isinstance(v, bool) or not isinstance(v, int | float) for v in values
    ):
        raise ValueError("Expected numeric coordinates matching the index dimension")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError("A finite nonzero vector is required")
    return [float(v / norm) for v in values]


class Index:
    """Bind the authorized tenant and embedding space once per request."""

    def __init__(
        self, database: Database, *, tenant: str, collection: str, model: str, dimension: int
    ):
        if not 1 <= dimension <= 16384:
            raise ValueError("Invalid vector dimension")
        self.db = database
        self.tenant = _identifier(tenant)
        self.collection = _identifier(collection)
        self.model = _identifier(model)
        self.dimension = dimension
        self._scope = {"tenant": self.tenant, "collection": self.collection, "model": self.model}

    def _where(self, table: sa.Table) -> sa.ColumnElement[bool]:
        return sa.and_(*(table.c[key] == value for key, value in self._scope.items()))

    async def replace(self, source: str, entries: Sequence[Chunk]) -> None:
        """Atomically upsert all chunks for one source, dropping obsolete trailing rows."""
        if not 1 <= len(entries) <= 4096:
            raise ValueError("Expected one to 4096 chunks per source")
        key = {**self._scope, "source": _identifier(source)}
        rows = []
        for i, chunk in enumerate(entries):
            if not chunk.text.strip() or len(chunk.text) > 65536 or "\x00" in chunk.text:
                raise ValueError("Invalid chunk text")
            rows.append(
                dict(
                    key,
                    position=i,
                    text=chunk.text,
                    embedding=_unit(chunk.embedding, self.dimension),
                    tags=_tags(chunk.tags),
                )
            )
        async with self.db.transaction() as tx:
            conn = tx.connection
            insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
            # Updating the parent serializes replacements of the same source.
            dimension = await conn.scalar(
                insert(sources)
                .values(**key, dimension=self.dimension)
                .on_conflict_do_update(
                    index_elements=list(key), set_={"dimension": sources.c.dimension}
                )
                .returning(sources.c.dimension)
            )
            if dimension != self.dimension:
                raise ValueError("Embedding dimension changed. Select a new model ID.")
            await conn.execute(chunks.delete().filter_by(**key))
            await conn.execute(chunks.insert(), rows)

    async def delete(self, source: str) -> bool:
        key = {**self._scope, "source": _identifier(source)}
        async with self.db.transaction() as tx:
            exists = await tx.connection.scalar(
                sources.update()
                .filter_by(**key)
                .values(dimension=sources.c.dimension)
                .returning(sources.c.dimension)
            )
            if exists != self.dimension:
                return False
            await tx.connection.execute(chunks.delete().filter_by(**key))
            await tx.connection.execute(sources.delete().filter_by(**key))
            return True

    def _rows(self) -> sa.Select[tuple[str, int, str, list[float], dict[str, str]]]:
        c = chunks.c
        return (
            sa.select(c.source, c.position, c.text, c.embedding, c.tags)
            .join(sources)
            .where(self._where(chunks), sources.c.dimension == self.dimension)
        )

    async def count(self) -> int:
        async with self.db.transaction() as tx:
            return int(
                await tx.connection.scalar(
                    sa.select(sa.func.count()).select_from(self._rows().subquery())
                )
                or 0
            )

    async def search(
        self,
        vector: Sequence[float],
        *,
        limit: int = 5,
        minimum: float = -1,
        tags: Mapping[str, str] | None = None,
        source: str | None = None,
    ) -> list[Hit]:
        if not 1 <= limit <= 100 or not -1 <= minimum <= 1:
            raise ValueError("Invalid result limit or similarity threshold")
        query = _unit(vector, self.dimension)
        filters = _tags(tags or {})
        statement = self._rows()
        if source is not None:
            statement = statement.where(chunks.c.source == _identifier(source))
        heap: list[tuple[float, str, int, Hit]] = []
        async with self.db.transaction() as tx, tx.connection.stream(statement) as result:
            async for row in result:
                if any(row.tags.get(k) != v for k, v in filters.items()):
                    continue
                score = max(-1.0, min(1.0, math.sumprod(query, row.embedding)))
                if score >= minimum:
                    hit = Hit(row.source, row.position, score, row.text, row.tags)
                    heapq.heappush(heap, (score, row.source, row.position, hit))
                    if len(heap) > limit:
                        heapq.heappop(heap)
        return [item[-1] for item in sorted(heap, reverse=True)]
