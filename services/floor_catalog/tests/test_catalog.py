"""Exercise real authentication, migrations, SQL and HTTP through the ASGI boundary."""

import asyncio
import os
import secrets
from uuid import uuid4

import asyncpg
import pytest
import sqlalchemy as sa
from floor_catalog.accounts import Directory, Role
from floor_catalog.api import build
from floor_catalog.config import Config, Source
from floor_catalog.migration import migrate
from floor_catalog.schema_v1 import floors
from network_core import NetworkError, NetworkRequest, NetworkResponse
from storage_core import Database
from testing_core import StubNetwork, api_client

ORG = "/api/v1/organizations/north"
LIST = ORG + "/floors"
ITEM = LIST + "/one"
REVS = ITEM + "/revisions"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
WALL = {"kind": "wall", "start": {"x": 0, "y": 0}, "end": {"x": 5, "y": 0}}
GEOMETRY = {"segments": [WALL]}
FIRST = {"id": "one", "name": "First", "location": "West"}


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.integration)])
async def url(request, tmp_path):
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'catalog.sqlite'}"
        return
    admin = os.getenv("CATALOG_TEST_POSTGRES_ADMIN")
    if not admin:
        pytest.skip("Set CATALOG_TEST_POSTGRES_ADMIN for disposable database tests")
    parsed = sa.make_url(admin).set(drivername="postgresql")
    connection = await asyncpg.connect(parsed.render_as_string(hide_password=False))
    db = "test_catalog_" + uuid4().hex
    try:
        await connection.execute(f"CREATE DATABASE {db}")
        try:
            yield parsed.set(database=db).render_as_string(hide_password=False)
        finally:
            await connection.execute(f"DROP DATABASE {db}")
    finally:
        await connection.close()


@pytest.fixture
async def prepared(url):
    password = secrets.token_urlsafe(24)
    async with Database(url) as db:
        if db.engine.dialect.name == "postgresql":
            from base_core import ConfigurationError
            from floor_catalog.migration import check_schema

            with pytest.raises(ConfigurationError):
                await check_schema(db)
        await migrate(db)
        await migrate(db)
        for role in Role:
            await Directory(db).add("north", role.value, role, password)
        await Directory(db).add("south", "admin", Role.ADMIN, password)
    return Config(url, secrets.token_bytes(32)), password


async def login(client, secret, name="admin", tenant="north"):
    result = await client.post(LOGIN, json={"login": name, "tenant": tenant, "password": secret})
    assert result.status_code == 200, result.status_code
    return {"Authorization": "Bearer " + result.json()["access_token"]}


async def test_identity_lifecycle_and_durability(prepared):
    config, password = prepared
    async with api_client(build(config)) as client:
        for path in ("/health/live", "/health/ready"):
            assert (await client.get(path)).status_code == 200
        schema = (await client.get("/openapi.json")).json()
        floors_api = schema["paths"]["/api/v1/organizations/{tenant}/floors"]["get"]
        assert floors_api["security"] and floors_api["parameters"][0]["name"] == "tenant"
        assert (await client.get(LIST)).status_code == 401
        assert (await client.get("/api/v1/snapshot")).status_code == 401
        payload = {"login": "admin", "tenant": "north", "password": password}
        for data in ({"login": "missing"}, {"login": "bad!"}, {"password": "no"}):
            result = await client.post(LOGIN, json=payload | data)
            assert result.status_code == 401 and password not in result.text
        pair = (await client.post(LOGIN, json=payload)).json()
        old = {"Authorization": "Bearer " + pair["access_token"]}
        assert (await client.post(LIST, headers=old, json=FIRST)).status_code == 201
    async with api_client(build(config)) as client:
        item = await client.get(ITEM, headers=old)
        assert item.json()["data"]["label"] == "West · First"
        assert item.headers["cache-control"] == "no-store"
        body = {"refresh_token": pair["refresh_token"]}
        refreshed = await client.post(REFRESH, json=body)
        assert refreshed.status_code == 200
        assert (await client.post(REFRESH, json=body)).status_code == 401
        assert (await client.get(ITEM, headers=old)).status_code == 401
        auth = {"Authorization": "Bearer " + refreshed.json()["access_token"]}
        assert (await client.post(LOGOUT, headers=auth)).status_code == 204
        assert (await client.get(ITEM, headers=auth)).status_code == 401
        active = await login(client, password)
        async with Database(config.url) as db:
            await Directory(db).disable("north", "admin")
        assert (await client.get(ITEM, headers=active)).status_code == 401
        assert (await client.post(LOGIN, json=payload)).status_code == 401
        assert await login(client, password, tenant="south")


async def test_permissions_paging_isolation_and_lost_updates(prepared):
    config, password = prepared
    async with api_client(build(config)) as client:
        viewer = await login(client, password, "viewer")
        editor = await login(client, password, "editor")
        south = await login(client, password, tenant="south")
        other = LIST.replace("north", "south")
        assert (await client.get(other, headers=editor)).status_code == 403
        assert (await client.post(LIST, json=FIRST, headers=viewer)).status_code == 403
        assert (await client.post(ORG + "/imports", headers=editor)).status_code == 403
        assert (
            await client.post(other, json=FIRST | {"name": "Private"}, headers=south)
        ).status_code == 201
        assert (await client.get(ITEM, headers=editor)).status_code == 404
        assert (await client.get(LIST, headers=editor)).json()["data"]["items"] == []
        for floor_id in ("two", "one"):
            assert (
                await client.post(LIST, json=FIRST | {"id": floor_id}, headers=editor)
            ).status_code == 201
        duplicate = await client.post(LIST, json=FIRST, headers=editor)
        assert duplicate.status_code == 409
        assert duplicate.json()["request_id"] == duplicate.headers["x-request-id"]
        assert (await client.get(LIST + "?page=0", headers=viewer)).status_code == 422
        page = (await client.get(LIST + "?size=1&page=2", headers=viewer)).json()["data"]
        assert page["pages"] == page["total"] == 2 and page["items"][0]["id"] == "two"
        empty = (await client.get(LIST + "?page=5", headers=viewer)).json()["data"]
        assert empty["total"] == 2 and empty["items"] == []
        updates = await asyncio.gather(
            *(
                client.put(ITEM, headers=editor, json={"name": name, "location": "", "version": 1})
                for name in ("Renamed", "Other")
            )
        )
        assert sorted(r.status_code for r in updates) == [200, 409]
        assert (await client.get(ITEM, headers=editor)).json()["data"]["version"] == 2
        assert (await client.get(other + "/one", headers=south)).json()["data"]["name"] == "Private"
        assert (
            await client.post(ITEM + "/archive", headers=editor, json={"version": 2})
        ).status_code == 403
        assert (await client.get(ORG + "/archive", headers=viewer)).status_code == 403


async def test_revision_workflow_and_rollback(prepared):
    config, password = prepared
    async with api_client(build(config)) as client:
        viewer = await login(client, password, "viewer")
        editor = await login(client, password, "editor")
        admin = await login(client, password)
        publish = REVS + "/1/publish"
        assert (
            await client.post(ITEM + "/archive", headers=admin, json={"version": 1})
        ).status_code == 404
        assert (await client.get(REVS, headers=editor)).status_code == 404
        await client.post(LIST, headers=admin, json=FIRST)
        assert (await client.post(publish, json={"version": 1}, headers=admin)).status_code == 409
        for line in (
            WALL | {"kind": "door"},
            WALL | {"start": WALL["end"]},
            WALL | {"start": {"x": 500, "y": 0}},
        ):
            invalid = {"version": 1, "geometry": {"segments": [line]}}
            assert (await client.post(REVS, headers=editor, json=invalid)).status_code == 422
        draft = {"version": 1, "geometry": GEOMETRY}
        saved = await client.post(REVS, headers=editor, json=draft)
        assert saved.status_code == 201 and saved.json()["data"]["version"] == 2
        assert (await client.post(REVS, headers=editor, json=draft)).status_code == 409
        assert (await client.get(ITEM + "/plan", headers=viewer)).status_code == 404
        assert (await client.get(REVS + "/1", headers=viewer)).status_code == 403
        assert (await client.get(REVS + "/1", headers=admin)).json()["data"][
            "created_by"
        ] == "editor"
        assert (await client.post(publish, json={"version": 2}, headers=editor)).status_code == 403
        assert (await client.post(publish, json={"version": 2}, headers=admin)).status_code == 200
        assert (await client.post(publish, json={"version": 3}, headers=admin)).status_code == 409
        assert (
            await client.post(REVS, headers=editor, json=draft | {"version": 3})
        ).status_code == 201
        assert (await client.post(publish, json={"version": 4}, headers=admin)).status_code == 409
        visible = (await client.get(ITEM + "/plan", headers=viewer)).json()["data"]
        assert visible["revision"] == 1 and visible["published_by"] == "admin"
        history = (await client.get(REVS, headers=admin)).json()["data"]
        assert history["total"] == 2 and history["items"][1]["published_at"] is None
        assert (
            await client.post(REVS + "/2/publish", json={"version": 4}, headers=admin)
        ).status_code == 200
        archived = await client.post(ITEM + "/archive", headers=admin, json={"version": 5})
        assert archived.json()["data"]["archived"]
        for path in (ITEM, REVS, REVS + "/1", ITEM + "/plan"):
            assert (await client.get(path, headers=admin)).status_code == 404
        assert (await client.get(ORG + "/archive", headers=admin)).json()["data"]["total"] == 1
        assert (await client.get("/api/v1/snapshot", headers=admin)).json()["floors"] == []
        assert (
            await client.post(ITEM + "/restore", headers=admin, json={"version": 6})
        ).status_code == 200
        assert (await client.get(ITEM + "/plan", headers=viewer)).json()["data"]["revision"] == 2


async def test_metadata_import(prepared):
    config, password = prepared
    source = Source("https://source.invalid", "north", secrets.token_hex(18))
    request = NetworkRequest(
        "/api/v1/snapshot",
        headers={"Accept-Encoding": "identity", "Authorization": "Bearer " + source.token},
    )
    network = StubNetwork()
    snapshot = {"organization": {"id": "north", "name": "North"}, "floors": [FIRST]}
    configured = Config(config.url, config.key, source=source)
    async with api_client(build(configured, network=network)) as client:
        admin = await login(client, password)
        south = await login(client, password, tenant="south")
        endpoint = ORG + "/imports"
        assert (
            await client.post(endpoint.replace("north", "south"), headers=south)
        ).status_code == 503
        assert not network.requests
        for data in (
            snapshot | {"organization": {"id": "south", "name": "Other"}},
            snapshot | {"floors": [FIRST, FIRST]},
            snapshot | {"floors": [FIRST, {"id": "bad!"}]},
        ):
            network.expect_json(request, data)
            assert (await client.post(endpoint, headers=admin)).status_code == 502
        for invalid in (
            NetworkError("failure"),
            NetworkResponse(200, b"." * 1_048_577),
            TimeoutError(),
        ):
            network.expect(request, invalid)
            result = await client.post(endpoint, headers=admin)
            assert result.status_code == 502 and source.token not in result.text
        assert (await client.get(LIST, headers=admin)).json()["data"]["items"] == []
        network.expect_json(request, snapshot)
        assert (await client.post(endpoint, headers=admin)).json()["data"] == {
            "inserted": 1,
            "skipped": 0,
        }
        network.expect_json(request, snapshot | {"floors": [FIRST | {"name": "Replaced"}]})
        assert (await client.post(endpoint, headers=admin)).json()["data"] == {
            "inserted": 0,
            "skipped": 1,
        }
        exported = (await client.get("/api/v1/snapshot", headers=admin)).json()
        assert exported["floors"] == [FIRST] and exported["organization"]["id"] == "north"
        network.verify()


async def test_request_boundaries(prepared):
    config, password = prepared
    async with api_client(build(config)) as client:
        admin = await login(client, password)
        assert (await client.post(ORG + "/imports", headers=admin)).status_code == 503
        for invalid in ({"id": "../"}, {"name": " "}, {"location": "a\x00b"}, {"tenant": "south"}):
            assert (await client.post(LIST, json=FIRST | invalid, headers=admin)).status_code == 422
        huge = await client.post(LIST, headers=admin, json={"name": "a" * 1_048_576})
        assert huge.status_code == 413
        async with Database(config.url) as db, db.transaction() as tx:
            await tx.connection.execute(
                floors.insert(), [dict(FIRST, tenant="north", id=f"f{i}") for i in range(501)]
            )
        assert (await client.get("/api/v1/snapshot", headers=admin)).status_code == 409
