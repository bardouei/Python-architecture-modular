import httpx
import pytest
from app_dependencies import current

from examples.catalog import app, demo_resources, floor_labels, last_catalog, lifespan


async def test_api():
    async with (
        lifespan(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        for _ in range(2):
            response = await client.get("/floors")
            assert response.status_code == 200
            assert response.json() == ["Building A · Ground floor", "Building A · First floor"]


async def test_catalog():
    async with demo_resources():
        assert await last_catalog() is None
        with pytest.raises(PermissionError):
            await floor_labels("another")
        assert await current().cache.load("catalog:another") is None
        labels = await floor_labels("demo")
        assert labels == [floor.label for floor in (await last_catalog()).floors]
