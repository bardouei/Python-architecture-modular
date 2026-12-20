import json

import httpx
import numpy as np
import pytest
from ai_core import (
    Answer,
    KnowledgeBase,
    LatentEmbeddings,
    Message,
    ProviderError,
    RemoteChat,
    RemoteEmbeddings,
    UnknownTerms,
    split_text,
)
from network_core import HTTPClient, NetworkError, NetworkRequest, NetworkResponse
from testing_core import StubNetwork
from vector_core import Index, create_vector_schema

DOCS = [
    "The help desk is in the west lobby.",
    "The east gallery serves lunch.",
    "Elevators stop at the west lobby.",
]


async def test_local_retrieval_and_persistence(tmp_path, modular_sandbox):
    model = LatentEmbeddings.fit(DOCS)
    path = tmp_path / "space.npz"
    model.save(path)
    restored = LatentEmbeddings.load(path)
    assert restored.model == model.model
    np.testing.assert_allclose(await model.embed(DOCS), await restored.embed(DOCS))
    db = modular_sandbox.database
    await create_vector_schema(db)
    index = Index(db, tenant="a", collection="docs", model=model.model, dimension=model.dimension)
    kb = KnowledgeBase(index, restored)
    for i, doc in enumerate(DOCS):
        await kb.ingest(f"floor-{i}", doc, tags={"language": "en"})
    answer = await kb.ask("help desk", tags={"language": "en"})
    assert answer.citations == (1,) and answer.sources[0].source == "floor-0"
    assert answer.text == DOCS[0] + " [1]"
    assert not await kb.search("lobby", tags={"language": "fr"})
    assert await kb.ask("unseen-words") == Answer("No matching evidence.", (), ())
    assert len(await kb.search("west lobby")) == 2
    assert split_text("a b c d e", size=3, overlap=1) == ["a b c", "c d e"]
    with pytest.raises(ValueError):
        KnowledgeBase(index, LatentEmbeddings.fit(DOCS[:2]))
    with pytest.raises(ValueError):
        await kb.search("")
    with pytest.raises(ValueError):
        await kb.ask("desk", context_chars=0)
    with pytest.raises(UnknownTerms):
        await model.embed(["unknown"])
    with pytest.raises(ValueError):
        await model.embed([])
    np.savez(path, version=2)
    with pytest.raises(ValueError):
        LatentEmbeddings.load(path)


async def test_chat_and_embeddings_transport_and_citations(modular_sandbox):
    answers = iter(["Try the lobby [1].", "Use a different source [9].", "Missing citation."])

    def handle(req):
        assert req.method == "POST"
        body = json.loads(req.content)
        if req.url.path == "/v1/embeddings":
            return httpx.Response(
                200,
                json={
                    "data": [{"index": i, "embedding": [1, 0]} for i in range(len(body["input"]))]
                },
            )
        assert req.url.path == "/v1/chat/completions"
        assert body["messages"][0]["role"] == "system"
        question = json.loads(body["messages"][1]["content"])
        assert question == {"question": "Where?", "evidence": [{"id": 1, "excerpt": "Lobby"}]}
        return httpx.Response(200, json={"choices": [{"message": {"content": next(answers)}}]})

    db = modular_sandbox.database
    await create_vector_schema(db)
    index = Index(db, tenant="north", collection="docs", model="test", dimension=2)
    async with HTTPClient(
        "https://provider.invalid", transport=httpx.MockTransport(handle)
    ) as client:
        embeddings = RemoteEmbeddings(client, "test", 2)
        chat = RemoteChat(client, "llm")
        kb = KnowledgeBase(index, embeddings, chat=chat)
        assert not (await kb.ask("Where?")).sources
        await kb.ingest("floor", "Lobby and stairs")
        result = await kb.ask("Where?", context_chars=5)
        assert result.text == "Try the lobby [1]." and result.sources[0].text == "Lobby and stairs"
        for _ in range(2):
            with pytest.raises(ProviderError):
                await kb.ask("Where?", context_chars=5)


async def test_remote_errors_and_batch_order():
    client = StubNetwork()
    chat = RemoteChat(client, "small")
    request = NetworkRequest.json_request(
        "/v1/chat/completions",
        {"model": "small", "messages": [{"role": "user", "content": "test"}]},
    )
    for body in (
        NetworkResponse(429, b""),
        NetworkResponse(200, b'{"choices":[]}'),
        NetworkError("private"),
    ):
        client.expect(request, body)
        with pytest.raises(ProviderError) as error:
            await chat.complete([Message("user", "test")])
        assert "private" not in str(error.value)
    embeddings = RemoteEmbeddings(client, "embed", 2)
    query = NetworkRequest.json_request("/v1/embeddings", {"model": "embed", "input": ["a", "b"]})
    a = {"index": 0, "embedding": [1, 0]}
    b = {"index": 1, "embedding": [0, 1]}
    client.expect_json(query, {"data": [b, a]})
    assert await embeddings.embed(["a", "b"]) == [[1, 0], [0, 1]]
    for records in (
        [a],
        [a, a],
        [b, None],
        [a, b | {"embedding": [1]}],
        [a, b | {"embedding": [0, 0]}],
    ):
        client.expect_json(query, {"data": records})
        with pytest.raises(ProviderError):
            await embeddings.embed(["a", "b"])
    with pytest.raises(ValueError):
        await chat.complete([])
    with pytest.raises(ValueError):
        await embeddings.embed([" "])
    client.verify()


def test_input_limits():
    for fail in (
        lambda: Message("user", ""),
        lambda: RemoteEmbeddings(StubNetwork(), "model", 0),
        lambda: split_text("a", size=2, overlap=2),
        lambda: split_text("a" * 66000),
        lambda: LatentEmbeddings.fit([]),
        lambda: LatentEmbeddings.fit(["!"]),
        lambda: LatentEmbeddings.fit(["ok", ""]),
        lambda: LatentEmbeddings(["a"], np.zeros(1), np.ones((1, 1))),
    ):
        with pytest.raises(ValueError):
            fail()
