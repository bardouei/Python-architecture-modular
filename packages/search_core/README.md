# SearchCore

Search a tenant-specific collection with local BM25 ranking or a configured Elasticsearch service.

```python
import asyncio
from search_core import LocalSearch, Document


async def main():
    search = LocalSearch("example")
    await search.put(Document("one", "Guide", "Local development instructions"))
    assert (await search.search("development"))[0].document.id == "one"
    await search.remove("one")


asyncio.run(main())
```

Create one in-memory LocalSearch instance per tenant. It tokenizes Unicode words and ranks matching terms. For Elasticsearch, inject `Elasticsearch(client, index, tenant)` with an authenticated NetworkCore client. Provision the index with a keyword tenant field and text title and text fields. IDs are tenant-prefixed. The host manages refresh timing and credentials.
