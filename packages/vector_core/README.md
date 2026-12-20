# VectorCore

Create a typed, tenant-specific embedding space and retrieve the closest chunks using exact cosine similarity.

```python
import asyncio
from storage_core import Database
from vector_core import Index, Chunk, create_vector_schema


async def main():
    async with Database() as db:
        await create_vector_schema(db)
        index = Index(db, tenant="demo", collection="notes", model="example", dimension=2)
        await index.replace("one", [Chunk("Example", [1, 0], {"lang": "en"})])
        (match,) = await index.search([1, 0], tags={"lang": "en"})
        assert match.source == "one" and match.score == 1
        await index.delete("one")


asyncio.run(main())
```

Use a tenant ID obtained through authorization. The model identifier must change whenever the embedding space changes. SQLite and PostgreSQL store rows in two dedicated tables. Use `metadata` for host migrations. Each replacement is atomic. Search streams rows into a bounded top-k heap. This is a linear scan for small and medium corpora. Benchmark your dataset before using it at scale.
