# AICore

Retrieve documents locally or connect an authenticated NetworkCore client to compatible chat and embedding endpoints.

```python
import asyncio
from ai_core import LatentEmbeddings, KnowledgeBase
from storage_core import Database
from vector_core import Index, create_vector_schema


async def main():
    texts = ["Invoicing runs on Fridays.", "The help desk opens on Mondays."]
    encoder = LatentEmbeddings.fit(texts)
    async with Database() as db:
        await create_vector_schema(db)
        index = Index(
            db, tenant="demo", collection="help", model=encoder.model, dimension=encoder.dimension
        )
        library = KnowledgeBase(index, encoder)
        for i, text in enumerate(texts):
            await library.ingest(str(i), text)
        answer = await library.ask("invoicing")
        assert answer.sources[0].source == "0"
        print(answer.text)


asyncio.run(main())
```

The offline encoder learns TF-IDF and truncated SVD from up to two million document-term cells. Save the fitted encoder and reuse it when reopening a persistent index. Questions with no matching vocabulary return no evidence. With no chat provider the answer is the best excerpt.

For generation, pass `chat=RemoteChat(client, model)` to `KnowledgeBase`. `RemoteEmbeddings(client, model, dimension)` is the alternative encoder. The client owns its origin, authentication and timeouts. Adapters default to `/v1/chat/completions` and `/v1/embeddings`. Ingestion sends chunks to a configured remote encoder. Generation sends the question and matched excerpts to the chat provider. Authorize the tenant and approve data sharing before enabling these adapters. Citation numbers must point to supplied excerpts. This does not establish that the generated claims follow from those excerpts.
