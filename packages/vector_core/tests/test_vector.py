import asyncio
import os
from uuid import uuid4

import pytest
from storage_core import Database
from vector_core import Chunk, Index, create_vector_schema


async def exercise(db):
    await create_vector_schema(db)
    tenant = uuid4().hex
    args = dict(tenant=tenant, collection="plans", model="small", dimension=2)
    index = Index(db, **args)
    secret = Index(db, **(args | {"tenant": tenant + "2"}))
    await secret.replace("alpha", [Chunk("private", [1, 0])])
    await index.replace(
        "alpha", [Chunk("east", [1, 0], {"kind": "public"}), Chunk("west", [-1, 0])]
    )
    await index.replace("beta", [Chunk("north", [0, 1])])
    assert await index.count() == 3
    assert [h.text for h in await index.search([2, 0], limit=2)] == ["east", "north"]
    assert (await index.search([1, 0], tags={"kind": "public"}))[0].score == 1
    assert not await index.search([0, 1], source="alpha", minimum=0.5)
    for variant in ({"collection": "other"}, {"model": "other"}, {"dimension": 3}):
        other = Index(db, **(args | variant))
        assert not await other.count()
        assert not await other.delete("alpha")
    with pytest.raises(ValueError):
        await Index(db, **(args | {"dimension": 3})).replace("alpha", [Chunk("test", [0, 1, 1])])
    for entry in (
        Chunk("", [0, 1]),
        Chunk("test", [0, 0]),
        Chunk("test", [0]),
        Chunk("test", [0, 1], {"": ""}),
    ):
        with pytest.raises(ValueError):
            await index.replace("alpha", [entry])
    assert await index.count() == 3
    await asyncio.gather(
        index.replace("alpha", [Chunk("new", [1, 0])]),
        index.replace("alpha", [Chunk("also", [0, 1])]),
    )
    assert await index.count() == 2
    assert await index.delete("alpha") and not await index.delete("alpha")
    assert await secret.count() == 1
    assert await secret.delete("alpha") and await index.delete("beta")


async def test_sqlite(tmp_path):
    url = f"sqlite:///{tmp_path / 'index.sqlite'}"
    async with Database(url) as db:
        await exercise(db)
        index = Index(db, tenant="a", collection="c", model="x", dimension=2)
        await index.replace("stored", [Chunk("saved", [0.5, 0.5])])
    async with Database(url) as db:
        index = Index(db, tenant="a", collection="c", model="x", dimension=2)
        assert (await index.search([1, 1]))[0].text == "saved"
        for kwargs in ({"tenant": ""}, {"dimension": 0}):
            with pytest.raises(ValueError):
                Index(db, **(dict(tenant="a", collection="c", model="x", dimension=2) | kwargs))
        with pytest.raises(ValueError):
            await index.search([1, 2], limit=0)
        with pytest.raises(ValueError):
            await index.replace("stored", [])


@pytest.mark.integration
async def test_postgres():
    if not (url := os.getenv("MODULAR_TEST_POSTGRES")):
        pytest.skip("Set MODULAR_TEST_POSTGRES")
    async with Database(url) as db:
        await exercise(db)
