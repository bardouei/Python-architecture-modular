import secrets
from typing import Annotated

import pytest
from api_core import (
    APIError,
    Envelope,
    Page,
    Pagination,
    auth_router,
    create_app,
    pagination,
    require_session,
    versioned_router,
)
from auth_core import (
    AccessPolicy,
    Account,
    Passwords,
    Principal,
    Session,
    Sessions,
    create_auth_schema,
)
from base_core.observability import current_span
from fastapi import Depends
from testing_core import api_client


async def test_authentication_and_role_boundary(modular_sandbox):
    db = modular_sandbox.database
    await create_auth_schema(db)
    passwords = Passwords()
    encoded = await passwords.hash("example password")

    class Directory:
        async def lookup(self, tenant, login):
            if login in {"reader", "guest"} and tenant == "test":
                return Account(Principal(login, tenant, frozenset({login})), encoded)
            return None

    sessions = Sessions(
        db,
        keys={"local": secrets.token_bytes(32)},
        active_key="local",
        issuer="example",
        audience="app",
    )
    guard = require_session(
        sessions, policy=AccessPolicy({"reader": {"list"}}), permission="list", tenant_path="tenant"
    )
    app = create_app("Catalog")
    app.include_router(auth_router(sessions, Directory(), passwords=passwords))
    router = versioned_router(2, prefix="/orgs")

    @router.get("/{tenant}/items")
    async def items(
        tenant: str,
        session: Annotated[Session, Depends(guard)],
        params: Annotated[Pagination, Depends(pagination)],
    ) -> Envelope[Page[str]]:
        return Envelope(data=params.slice(["a", "b", "c"]))

    app.include_router(router)
    async with api_client(app) as client:
        route = "/api/v2/orgs/test/items"
        r = await client.get(route)
        assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Bearer"
        assert r.json()["request_id"] == r.headers["x-request-id"]
        creds = {"login": "reader", "tenant": "test", "password": "example password"}
        r = await client.post("/api/v1/auth/login", json={**creds, "password": "bad"})
        assert r.status_code == 401 and "bad" not in r.text
        r = await client.post("/api/v1/auth/login", json={**creds, "roles": ["admin"]})
        assert r.status_code == 422 and "example password" not in r.text
        for role in ["guest", "reader"]:
            r = await client.post("/api/v1/auth/login", json={**creds, "login": role})
            assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
            pair = r.json()
            auth = {"Authorization": "Bearer " + pair["access_token"]}
            if role == "guest":
                assert (await client.get(route, headers=auth)).status_code == 403
        assert (await client.get("/api/v2/orgs/other/items", headers=auth)).status_code == 403
        page = await client.get(route + "?page=2&size=2", headers=auth)
        assert page.json()["data"] == {"items": ["c"], "total": 3, "page": 2, "size": 2, "pages": 2}
        assert (await client.get(route + "?size=101", headers=auth)).status_code == 422
        new = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]}
        )
        assert new.status_code == 200 and new.json()["refresh_token"] != pair["refresh_token"]
        assert (await client.get(route, headers=auth)).status_code == 401
        auth = {"Authorization": "Bearer " + new.json()["access_token"]}
        assert (await client.post("/api/v1/auth/logout", headers=auth)).status_code == 204
        assert (await client.get(route, headers=auth)).status_code == 401
        assert "/api/v2/orgs/{tenant}/items" in (await client.get("/openapi.json")).json()["paths"]


async def test_error_shapes_and_tracing():
    app = create_app("Sample", trust_trace=True, docs=False)

    @app.get("/fail")
    async def fail():
        raise RuntimeError("internal detail")

    @app.get("/denied")
    async def denied():
        raise APIError(409, "conflict", "Record changed")

    @app.get("/trace")
    async def traced():
        return {"trace": current_span().trace_id}

    async with api_client(app) as client:
        for path, status in [
            ("/missing", 404),
            ("/fail", 500),
            ("/denied", 409),
            ("/openapi.json", 404),
        ]:
            response = await client.get(path)
            assert response.status_code == status and "internal detail" not in response.text
            assert response.json()["request_id"] == response.headers["x-request-id"]
        trace_id = "a" * 32
        response = await client.get(
            "/trace", headers={"traceparent": f"00-{trace_id}-1234567890abcdef-01"}
        )
        assert response.json()["trace"] == trace_id and trace_id in response.headers["traceparent"]
    assert current_span() is None


def test_invalid_config():
    with pytest.raises(ValueError):
        versioned_router(0)
    with pytest.raises(ValueError):
        versioned_router(prefix="missing-slash")
    with pytest.raises(ValueError):
        Pagination(page=2, size=3).result([1], total=2)
    with pytest.raises(ValueError):
        APIError(200, "invalid", "oops")


async def test_login_throttle(modular_sandbox, modular_clock):
    from unittest.mock import AsyncMock

    from api_core import SlidingWindow

    with pytest.raises(ValueError):
        SlidingWindow(window=0)
    limiter = SlidingWindow(limit=1, window=10, capacity=1, clock=modular_clock)
    db = modular_sandbox.database
    await create_auth_schema(db)
    sessions = Sessions(
        db, keys={"x": secrets.token_bytes(32)}, active_key="x", issuer="a", audience="b"
    )
    with pytest.raises(ValueError):
        require_session(sessions, permission="read")
    accounts = AsyncMock()
    accounts.lookup.return_value = None
    app = create_app("test")
    app.include_router(auth_router(sessions, accounts, throttle=limiter))
    async with api_client(app) as client:
        payload = {"login": "test", "password": "attempt", "tenant": "example"}
        assert (await client.post("/api/v1/auth/login", json=payload)).status_code == 401
        r = await client.post(
            "/api/v1/auth/login", json=payload, headers={"X-Forwarded-For": "192.0.2.1"}
        )
        assert r.status_code == 429 and r.headers["retry-after"] == "10"
        assert accounts.lookup.await_count == 1
        assert await limiter.retry_after("another") == 10
        modular_clock.advance(10)
        assert (await client.post("/api/v1/auth/login", json=payload)).status_code == 401
    window = SlidingWindow(limit=2, window=2, clock=modular_clock)
    assert await window.retry_after("a") == 0
    modular_clock.advance(1)
    assert await window.retry_after("a") == 0
    modular_clock.advance(1)
    assert await window.retry_after("a") == 0


async def test_stream_failure_is_propagated_after_headers():
    from unittest.mock import AsyncMock

    from api_core import RequestContext

    async def broken(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("stream failed")

    sender = AsyncMock()
    with pytest.raises(RuntimeError, match="stream failed"):
        await RequestContext(broken)({"type": "http"}, AsyncMock(), sender)
    assert sender.await_count == 1
