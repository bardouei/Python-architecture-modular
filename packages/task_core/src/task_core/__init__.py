"""Persistent at-least-once jobs with SQL leases, delayed runs and retries."""

import asyncio
import json
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from storage_core import Database

metadata = sa.MetaData()
jobs = sa.Table(
    "modular_jobs",
    metadata,
    sa.Column("queue", sa.String(96), primary_key=True),
    sa.Column("id", sa.String(128), primary_key=True),
    sa.Column("kind", sa.String(128), nullable=False),
    sa.Column("payload", sa.JSON, nullable=False),
    sa.Column("due", sa.Float, nullable=False),
    sa.Column("interval", sa.Float),
    sa.Column("state", sa.String(16), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("max_attempts", sa.Integer, nullable=False),
    sa.Column("lease", sa.String(32)),
    sa.Column("deadline", sa.Float),
)
c = jobs.c
sa.Index("modular_jobs_due", c.queue, c.state, c.due)


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    payload: dict[str, Any] = field(repr=False)
    attempts: int
    lease: str = field(repr=False)


class LostLease(Exception):
    """The job timed out or has already been handled."""


class Queue:
    def __init__(
        self, db: Database, name: str, *, clock: Callable[[], float] = time.time, lease: float = 60
    ):
        if not name.strip() or len(name) > 96 or not math.isfinite(lease) or lease <= 0:
            raise ValueError("Invalid queue")
        self.db = db
        self.name = name
        self.clock = clock
        self.lease = lease

    async def initialize(self) -> None:
        async with self.db.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)

    async def schedule(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        delay: float = 0,
        interval: float | None = None,
        max_attempts: int = 3,
        job_id: str | None = None,
    ) -> str:
        identifier = uuid4().hex if job_id is None else job_id
        if (
            not kind.strip()
            or not identifier.strip()
            or max(len(kind), len(identifier)) > 128
            or not math.isfinite(delay)
            or delay < 0
            or max_attempts < 1
            or (interval is not None and (not math.isfinite(interval) or interval <= 0))
        ):
            raise ValueError("Invalid schedule")
        json.dumps(payload, allow_nan=False)
        async with self.db.transaction() as tx:
            await tx.connection.execute(
                jobs.insert().values(
                    queue=self.name,
                    id=identifier,
                    kind=kind,
                    payload=payload,
                    due=self.clock() + delay,
                    interval=interval,
                    state="queued",
                    attempts=0,
                    max_attempts=max_attempts,
                )
            )
        return identifier

    async def state(self, job_id: str) -> str | None:
        async with self.db.transaction() as tx:
            return await tx.connection.scalar(
                sa.select(c.state).where(c.queue == self.name, c.id == job_id)
            )

    async def cancel(self, job_id: str) -> bool:
        async with self.db.transaction() as tx:
            result = await tx.connection.execute(
                jobs.update()
                .where(c.queue == self.name, c.id == job_id, c.state == "queued")
                .values(state="cancelled")
            )
            return bool(result.rowcount)

    async def claim(self) -> Job | None:
        now = self.clock()
        lease = uuid4().hex
        expired = sa.and_(c.state == "running", c.deadline <= now)
        ready = sa.and_(
            c.queue == self.name,
            c.attempts < c.max_attempts,
            sa.or_(sa.and_(c.state == "queued", c.due <= now), expired),
        )
        candidate = (
            sa.select(c.id)
            .where(ready)
            .order_by(c.due, c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        async with self.db.transaction() as tx:
            await tx.connection.execute(
                jobs.update()
                .where(c.queue == self.name, expired, c.attempts >= c.max_attempts)
                .values(state="dead", lease=None, deadline=None)
            )
            row = (
                await tx.connection.execute(
                    jobs.update()
                    .where(ready, c.id == candidate)
                    .values(
                        state="running",
                        attempts=c.attempts + 1,
                        lease=lease,
                        deadline=now + self.lease,
                    )
                    .returning(c.id, c.kind, c.payload, c.attempts)
                )
            ).one_or_none()
        return Job(row.id, row.kind, row.payload, row.attempts, lease) if row else None

    async def finish(self, job: Job, *, success: bool) -> None:
        now = self.clock()
        stmt = (
            jobs.update()
            .where(
                c.queue == self.name,
                c.id == job.id,
                c.lease == job.lease,
                c.state == "running",
                c.deadline > now,
            )
            .values(lease=None, deadline=None)
        )
        if success:
            stmt = stmt.values(
                state=sa.case((c.interval.is_not(None), "queued"), else_="done"),
                due=now + sa.func.coalesce(c.interval, 0.0),
                attempts=sa.case((c.interval.is_not(None), 0), else_=c.attempts),
            )
        else:
            stmt = stmt.values(
                state=sa.case((c.attempts >= c.max_attempts, "dead"), else_="queued"),
                due=now + 2 ** min(10, job.attempts - 1),
            )
        async with self.db.transaction() as tx:
            if not (await tx.connection.execute(stmt)).rowcount:
                raise LostLease(job.id)


class Worker:
    def __init__(self, queue: Queue, handlers: Mapping[str, Callable[[Job], Awaitable[None]]]):
        self.queue = queue
        self.handlers = dict(handlers)

    async def once(self) -> bool:
        job = await self.queue.claim()
        if job is None:
            return False
        try:
            async with asyncio.timeout(self.queue.lease * 0.9):
                await self.handlers[job.kind](job)
        except Exception:
            await self.queue.finish(job, success=False)
        else:
            await self.queue.finish(job, success=True)
        return True

    async def run(self, stop: asyncio.Event, *, poll: float = 0.5) -> None:
        if poll <= 0:
            raise ValueError("Expected a positive poll interval")
        while not stop.is_set():
            if not await self.once():
                try:
                    await asyncio.wait_for(stop.wait(), poll)
                except TimeoutError:
                    continue
