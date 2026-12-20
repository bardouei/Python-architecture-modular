import json

import httpx
import pytest
from network_core import HTTPClient, NetworkError
from search_core import Document, Elasticsearch, LocalSearch


async def test_local():
    local = LocalSearch("acme")
    await local.put(Document("a", "Café", "Coffee coffee coffee"))
    await local.put(Document("b", "Kitchen", "Coffee and tea"))
    assert (await local.search("COFFEE", limit=1))[0].document.id == "a"
    assert (await local.search("café"))[0].document.id == "a"
    await local.put(Document("a", "Room", "Lunch"))
    assert not await local.search("café")
    assert not await LocalSearch("other").search("Lunch")
    await local.remove("a")
    assert not await local.search("lunch")
    with pytest.raises(ValueError):
        await local.search("")
    with pytest.raises(ValueError):
        Document("x", "  ", "a")


async def test_elastic():
    doc = Document("x", "About", "Company")
    records = []

    def handler(req):
        if req.method == "PUT":
            assert req.url.path == "/pages/_doc/team:x"
            records.append(json.loads(req.content))
            return httpx.Response(201)
        if req.method == "DELETE":
            return httpx.Response(404)
        assert json.loads(req.content)["query"]["bool"]["filter"] == [{"term": {"tenant": "team"}}]
        return httpx.Response(200, json={"hits": {"hits": [{"_source": records[0], "_score": 1}]}})

    async with HTTPClient(
        "https://search.invalid", transport=httpx.MockTransport(handler)
    ) as client:
        index = Elasticsearch(client, "pages", "team")
        await index.put(doc)
        assert (await index.search("About"))[0].document == doc
        records[0]["tenant"] = "other"
        with pytest.raises(NetworkError):
            await index.search("About")
        await index.remove("x")
        with pytest.raises(ValueError):
            Elasticsearch(client, "../docs", "tenant")
        with pytest.raises(ValueError):
            LocalSearch("bad/")


async def test_error_responses():
    from network_core import NetworkResponse

    class Client:
        async def send(self, req):
            if req.method == "DELETE":
                raise NetworkError("Failed", status_code=503)
            return NetworkResponse(200, next(responses))

    responses = iter([b"null", b'{"hits":{"hits":42}}'])
    index = Elasticsearch(Client(), "pages", "tenant")
    for _ in range(2):
        with pytest.raises(NetworkError):
            await index.search("query")
    with pytest.raises(NetworkError):
        await index.remove("a")
