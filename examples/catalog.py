"""Offline demo of the floor catalog. No credentials or external I/O."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from app_dependencies import Dependencies, Settings, current, live, scope
from base_core import AppEnvironment
from fastapi import FastAPI, Request
from floor_catalog.geometry import CatalogSnapshot, Floor, Organization
from network_core import HTTPClient, NetworkRequest
from pydantic import BaseModel, ConfigDict
from storage_core import NotFound


class CatalogDTO(BaseModel):
    """Validate the incoming catalog snapshot."""

    model_config = ConfigDict(strict=True)
    organization: Organization
    floors: list[Floor]

    def domain(self) -> CatalogSnapshot:
        return CatalogSnapshot(self.organization, tuple(self.floors))


def fixture(request: httpx.Request) -> httpx.Response:
    if request.url.path != "/api/v1/snapshot" or request.method != "GET":
        return httpx.Response(404)
    return httpx.Response(
        200,
        json={
            "organization": {"id": "demo", "name": "Example Organization"},
            "floors": [
                {"id": "f1", "name": "Ground floor", "location": "Building A"},
                {"id": "f2", "name": "First floor", "location": "Building A"},
            ],
        },
    )


@asynccontextmanager
async def demo_resources() -> AsyncIterator[Dependencies]:
    settings = Settings(environment=AppEnvironment.DEVELOPMENT, database_url="sqlite:///:memory:")
    async with (
        live(settings) as deps,
        HTTPClient("https://catalog.invalid", transport=httpx.MockTransport(fixture)) as client,
    ):
        assert deps.database is not None
        await deps.database.create_schema()
        with scope(network=client) as configured:
            yield configured


async def floor_labels(organization_id: str) -> list[str]:
    """The caller supplies the authorized organization, never the incoming query."""
    deps = current()
    if deps.database is None:
        raise RuntimeError("Missing catalog database")
    key = f"catalog:{organization_id}"
    cached = await deps.cache.load(key)
    missing = cached is None
    if cached is None:
        response = await deps.network.send(NetworkRequest("/api/v1/snapshot"))
        cached = response.data
    dto = CatalogDTO.model_validate_json(cached)
    catalog = dto.domain()
    if catalog.organization.id != organization_id:
        raise PermissionError("Unexpected organization")
    store = deps.database.records("demo.catalog")
    if missing:
        await store.save(organization_id, dto.model_dump(mode="json", by_alias=True))
        await deps.cache.save(key, cached, ttl=60)
    return [floor.label for floor in catalog.floors]


async def last_catalog() -> CatalogSnapshot | None:
    db = current().database
    if db is None:
        raise RuntimeError("Missing catalog database")
    try:
        stored = await db.records("demo.catalog").fetch("demo")
    except NotFound:
        return None
    return CatalogDTO.model_validate_json(json.dumps(stored)).domain()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with demo_resources() as resources:
        app.state.resources = resources
        yield


app = FastAPI(title="Offline floor catalog", lifespan=lifespan)


@app.get("/floors")
async def floors(request: Request) -> list[str]:
    # ASGI runs the lifespan and requests in distinct tasks.
    with scope(request.app.state.resources):
        return await floor_labels("demo")


async def main() -> None:
    async with demo_resources():
        for label in await floor_labels("demo"):
            print(label)
        saved = await last_catalog()
        assert saved is not None
        print(f"SQLite: {len(saved.floors)} floors")


if __name__ == "__main__":
    asyncio.run(main())
