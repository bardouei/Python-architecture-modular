"""Offline demo of versioned requests, password login, tenant checks and logout."""

import asyncio
import secrets
from typing import Annotated

from api_core import (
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
from fastapi import Depends
from testing_core import api_client

from .catalog import demo_resources, floor_labels


class DemoDirectory:
    def __init__(self, encoded: str) -> None:
        self._account = Account(Principal("demo-user", "demo", frozenset({"reader"})), encoded)

    async def lookup(self, tenant: str, login: str) -> Account | None:
        return self._account if (tenant, login) == ("demo", "reader") else None


async def main() -> None:
    async with demo_resources() as resources:
        assert resources.database is not None
        await create_auth_schema(resources.database)
        passwords = Passwords()
        password = secrets.token_urlsafe(24)
        accounts = DemoDirectory(await passwords.hash(password))
        sessions = Sessions(
            resources.database,
            issuer="offline-example",
            audience="catalog",
            keys={"demo": secrets.token_bytes(32)},
            active_key="demo",
        )
        app = create_app("Offline catalog")
        app.include_router(auth_router(sessions, accounts, passwords=passwords))
        policy = AccessPolicy({"reader": {"floor.view"}})
        guard = require_session(
            sessions, policy=policy, permission="floor.view", tenant_path="tenant"
        )
        routes = versioned_router(prefix="/organizations")

        @routes.get("/{tenant}/floors")
        async def floors(
            session: Annotated[Session, Depends(guard)],
            params: Annotated[Pagination, Depends(pagination)],
            tenant: str,
        ) -> Envelope[Page[str]]:
            labels = await floor_labels(session.principal.tenant)
            return Envelope(data=params.slice(labels))

        app.include_router(routes)
        async with api_client(app) as client:
            response = await client.post(
                "/api/v1/auth/login",
                json={"login": "reader", "tenant": "demo", "password": password},
            )
            response.raise_for_status()
            headers = {"Authorization": "Bearer " + response.json()["access_token"]}
            url = "/api/v1/organizations/demo/floors"
            catalog = await client.get(url, params={"size": 1}, headers=headers)
            catalog.raise_for_status()
            print(catalog.json()["data"])
            assert (
                await client.get(url.replace("/demo/", "/other/"), headers=headers)
            ).status_code == 403
            logout = await client.post("/api/v1/auth/logout", headers=headers)
            logout.raise_for_status()
            assert (await client.get(url, headers=headers)).status_code == 401
            print("Cross-tenant access denied. Session revoked.")


if __name__ == "__main__":
    asyncio.run(main())
