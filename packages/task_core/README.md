# TaskCore

Schedule durable jobs using SQLite or PostgreSQL, then claim them from an asynchronous worker.

```python
import asyncio
from storage_core import Database
from task_core import Queue, Worker


async def main():
    async with Database() as db:
        queue = Queue(db, "work")
        await queue.initialize()

        async def handler(job):
            print(job.payload["value"])

        job_id = await queue.schedule("print", {"value": 7})
        await Worker(queue, {"print": handler}).once()
        assert await queue.state(job_id) == "done"


asyncio.run(main())
```

Delay, interval and lease use seconds. Recurrence is measured from successful completion. The handler budget is 90% of the lease. Failed attempts use exponential backoff. Exhausted jobs enter the dead state. `Worker.run(stop)` polls until an asyncio event is set. Delivery is at least once. Make handlers idempotent and reserve a unique ID when scheduling. The host manages terminal row retention, clock synchronization and database migrations.
