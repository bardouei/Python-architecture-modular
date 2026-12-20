import asyncio
import os
from uuid import uuid4

import pytest
from storage_core import Database
from task_core import LostLease, Queue, Worker
from testing_core import ManualClock


async def exercise(db):
    clock = ManualClock()
    queue = Queue(db, uuid4().hex, clock=clock, lease=10)
    await queue.initialize()
    job_id = await queue.schedule("work", {}, delay=1, max_attempts=2)
    assert await queue.claim() is None
    clock.advance(1)
    claimed = await asyncio.gather(queue.claim(), queue.claim())
    assert claimed.count(None) == 1
    old = next(j for j in claimed if j)
    clock.advance(11)
    current = await queue.claim()
    with pytest.raises(LostLease):
        await queue.finish(old, success=True)
    await queue.finish(current, success=False)
    assert await queue.state(job_id) == "dead"
    stop = asyncio.Event()
    calls = []

    async def handle(job):
        calls.append(job.id)
        if len(calls) == 1:
            raise ValueError
        stop.set()

    worker = Worker(queue, {"work": handle})
    done = await queue.schedule("work", {"a": 1})
    await worker.once()
    assert await queue.state(done) == "queued" and not await worker.once()
    clock.advance(1)
    await asyncio.wait_for(worker.run(stop), 3)
    assert await queue.state(done) == "done"
    recurring = await queue.schedule("work", {}, interval=5)
    assert await worker.once() and not await worker.once()
    clock.advance(5)
    assert await worker.once() and await queue.cancel(recurring)
    assert not await queue.cancel(recurring)
    lost = await queue.schedule("work", {}, max_attempts=1)
    assert await queue.claim()
    clock.advance(11)
    assert not await queue.claim() and await queue.state(lost) == "dead"


async def test_queue(modular_sandbox):
    await exercise(modular_sandbox.database)
    with pytest.raises(ValueError):
        Queue(modular_sandbox.database, "")
    q = Queue(modular_sandbox.database, "test")
    with pytest.raises(ValueError):
        await q.schedule("test", {}, delay=-1)
    with pytest.raises(ValueError):
        await Worker(q, {}).run(asyncio.Event(), poll=0)


@pytest.mark.integration
async def test_pg():
    if not (url := os.getenv("MODULAR_TEST_POSTGRES")):
        pytest.skip("Set MODULAR_TEST_POSTGRES")
    async with Database(url) as db:
        await exercise(db)


async def test_idle_worker_stops(modular_sandbox):
    queue = Queue(modular_sandbox.database, "idle")
    await queue.initialize()
    stop = asyncio.Event()
    task = asyncio.create_task(Worker(queue, {}).run(stop, poll=0.01))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 1)
