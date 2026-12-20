"""Tenant-scoped SQL operations. Version checks and writes share one statement."""

import time
from typing import Any

import sqlalchemy as sa
from api_core import Page, Pagination
from auth_core import Principal
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncConnection
from storage_core import Database

from .models import Draft, EditFloor, FloorView, ImportResult, NewFloor, Plan, Revision
from .schema_v1 import floors, plans


class Missing(Exception):
    """The resource is unavailable within the requesting organization."""


class Conflict(Exception):
    """A duplicate, stale version or invalid transition."""


async def _page[T](
    conn: AsyncConnection, query: sa.Select[Any], params: Pagination, model: type[T], key: str
) -> Page[T]:
    # Fetch rows and total from one snapshot even when the requested page is empty.
    matched = query.cte("matched")
    total = sa.select(sa.func.count().label("total")).select_from(matched).subquery()
    items = (
        sa.select(matched)
        .order_by(matched.c[key])
        .offset(params.offset)
        .limit(params.size)
        .subquery()
    )
    result = (
        (
            await conn.execute(
                sa.select(total, items)
                .select_from(total.outerjoin(items, sa.true()))
                .order_by(items.c[key])
            )
        )
        .mappings()
        .all()
    )
    return params.result(
        [model(**dict(row)) for row in result if row[key] is not None], total=result[0]["total"]
    )


class Catalog:
    def __init__(self, db: Database, principal: Principal):
        self.db = db
        self.tenant = principal.tenant
        self.author = principal.subject

    def _floor(self, floor_id: str) -> sa.ColumnElement[bool]:
        return sa.and_(floors.c.tenant == self.tenant, floors.c.id == floor_id)

    def _plan(self, floor_id: str) -> sa.ColumnElement[bool]:
        return sa.and_(plans.c.tenant == self.tenant, plans.c.floor_id == floor_id)

    async def list_floors(self, params: Pagination, archived: bool) -> Page[FloorView]:
        query = sa.select(floors).where(
            floors.c.tenant == self.tenant, floors.c.archived == archived
        )
        async with self.db.transaction() as tx:
            return await _page(tx.connection, query, params, FloorView, "id")

    async def get(self, floor_id: str) -> FloorView:
        async with self.db.transaction() as tx:
            row = (
                (
                    await tx.connection.execute(
                        sa.select(floors).where(self._floor(floor_id), floors.c.archived.is_(False))
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise Missing
        return FloorView.model_validate(row)

    async def _insert(self, conn: AsyncConnection, value: NewFloor) -> FloorView | None:
        insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
        stmt = (
            insert(floors)
            .values(tenant=self.tenant, **value.model_dump())
            .on_conflict_do_nothing(index_elements=["tenant", "id"])
            .returning(floors)
        )
        row = (await conn.execute(stmt)).mappings().one_or_none()
        return FloorView.model_validate(row) if row is not None else None

    async def create(self, value: NewFloor) -> FloorView:
        async with self.db.transaction() as tx:
            added = await self._insert(tx.connection, value)
            if added is None:
                raise Conflict("This floor ID is already in use.")
            return added

    async def import_floors(self, values: list[NewFloor]) -> ImportResult:
        count = 0
        async with self.db.transaction() as tx:
            for floor in sorted(values, key=lambda x: x.id):
                if await self._insert(tx.connection, floor):
                    count += 1
        return ImportResult(inserted=count, skipped=len(values) - count)

    async def _change(
        self,
        conn: AsyncConnection,
        floor_id: str,
        version: int,
        *,
        restore: bool = False,
        **changes: object,
    ) -> FloorView:
        stmt = (
            floors.update()
            .where(self._floor(floor_id), floors.c.version == version, floors.c.archived == restore)
            .values(version=floors.c.version + 1, **changes)
            .returning(floors)
        )
        row = (await conn.execute(stmt)).mappings().one_or_none()
        if row is None:
            found = await conn.scalar(
                sa.select(floors.c.id).where(self._floor(floor_id), floors.c.archived == restore)
            )
            if found is None:
                raise Missing
            raise Conflict("The floor changed. Reload it before retrying.")
        return FloorView.model_validate(row)

    async def edit(self, floor_id: str, edit: EditFloor) -> FloorView:
        async with self.db.transaction() as tx:
            return await self._change(
                tx.connection, floor_id, edit.version, name=edit.name, location=edit.location
            )

    async def archive(self, floor_id: str, version: int, *, restore: bool = False) -> FloorView:
        async with self.db.transaction() as tx:
            return await self._change(
                tx.connection, floor_id, version, restore=restore, archived=not restore
            )

    async def draft(self, floor_id: str, draft: Draft) -> FloorView:
        async with self.db.transaction() as tx:
            floor = await self._change(
                tx.connection, floor_id, draft.version, latest=floors.c.latest + 1
            )
            await tx.connection.execute(
                plans.insert().values(
                    tenant=self.tenant,
                    floor_id=floor_id,
                    revision=floor.latest,
                    geometry=draft.geometry.model_dump(mode="json"),
                    created_by=self.author,
                    created_at=int(time.time()),
                )
            )
            return floor

    async def publish(self, floor_id: str, version: int, revision: int) -> FloorView:
        async with self.db.transaction() as tx:
            # Any exception below rolls back the pointer and the version bump together.
            floor = await self._change(
                tx.connection, floor_id, version, published=sa.func.nullif(floors.c.latest, 0)
            )
            if revision != floor.latest:
                raise Conflict("Only the newest draft may be published.")
            result = await tx.connection.execute(
                plans.update()
                .where(
                    self._plan(floor_id),
                    plans.c.revision == revision,
                    plans.c.published_at.is_(None),
                )
                .values(published_at=int(time.time()), published_by=self.author)
            )
            if not result.rowcount:
                raise Conflict("This revision was already published.")
            return floor

    async def history(self, floor_id: str, params: Pagination) -> Page[Revision]:
        async with self.db.transaction() as tx:
            exists = await tx.connection.scalar(
                sa.select(floors.c.id).where(self._floor(floor_id), floors.c.archived.is_(False))
            )
            if exists is None:
                raise Missing
            query = sa.select(
                plans.c.revision,
                plans.c.created_by,
                plans.c.created_at,
                plans.c.published_by,
                plans.c.published_at,
            ).where(self._plan(floor_id))
            return await _page(tx.connection, query, params, Revision, "revision")

    async def plan(self, floor_id: str, revision: int | None = None) -> Plan:
        target = floors.c.published if revision is None else revision
        query = (
            sa.select(plans)
            .join(floors)
            .where(self._plan(floor_id), floors.c.archived.is_(False), plans.c.revision == target)
        )
        async with self.db.transaction() as tx:
            row = (await tx.connection.execute(query)).mappings().one_or_none()
        if row is None:
            raise Missing
        return Plan.model_validate(row)

    async def snapshot(self) -> list[NewFloor]:
        query = (
            sa.select(floors.c.id, floors.c.name, floors.c.location)
            .where(floors.c.tenant == self.tenant, floors.c.archived.is_(False))
            .order_by(floors.c.id)
            .limit(501)
        )
        async with self.db.transaction() as tx:
            rows = (await tx.connection.execute(query)).mappings().all()
        if len(rows) > 500:
            raise Conflict("Snapshot limit exceeded. Use the paginated floor list.")
        return [NewFloor.model_validate(row) for row in rows]
