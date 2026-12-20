"""A generic, tenant-authorized file processing workflow without external providers."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from auth_core import AccessPolicy, Principal
from event_core import Event, LocalBroker
from file_core import Files
from observability_core import Monitor
from search_core import Document, LocalSearch
from storage_core import Database, LocalObjects
from task_core import Job, Queue, Worker
from tenant_core import Directory


async def main() -> None:
    async with Database() as db:
        directory = Directory(db, {"editor"})
        await directory.initialize()
        await directory.provision("demo", "Example group", "owner")
        policy = AccessPolicy({"owner": {"upload"}})
        actor = await directory.authorize(
            Principal("owner", "demo", frozenset()), "demo", policy, "upload"
        )
        queue = Queue(db, actor.tenant)
        await queue.initialize()
        monitor = Monitor()
        broker = LocalBroker()
        search = LocalSearch(actor.tenant)
        with TemporaryDirectory() as tmp:
            files = Files(LocalObjects(Path(tmp)), tenant=actor.tenant)
            file = await files.upload("guide.txt", "text/plain", b"An example workspace guide")
            await queue.schedule("index", {"file_id": file.id})

            async def index(job: Job) -> None:
                with monitor.operation("index"):
                    meta, data = await files.download(job.payload["file_id"])
                    await search.put(Document(meta.id, meta.name, data.decode()))
                    await broker.publish(actor.tenant, Event("indexed", {"name": meta.name}))

            worker = Worker(queue, {"index": index})
            async with broker.subscribe(actor.tenant) as events:
                await worker.once()
                event = await asyncio.wait_for(anext(events), 2)
                result = await search.search("workspace", limit=1)
                if result[0].document.title != event.data["name"]:
                    raise RuntimeError("Indexed result does not match the event")
                print(f"Indexed {result[0].document.title}")
        monitor.close()


if __name__ == "__main__":
    asyncio.run(main())
