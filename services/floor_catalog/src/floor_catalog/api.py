"""Composition root for the versioned floor catalog."""

from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated

import sqlalchemy as sa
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
from api_core.contracts import ErrorResponse
from app_dependencies import Dependencies, scope
from auth_core import AuthenticationError, Session, Sessions
from base_core.observability import structured_logger
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from network_core import HTTPClient, NetworkClient
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from storage_core import Database

from .accounts import Directory, policy
from .catalog import Catalog, Conflict, Missing
from .config import Config
from .exchange import Organization, Snapshot, check_size, pull
from .migration import check_schema
from .models import (
    Change,
    Draft,
    EditFloor,
    FloorView,
    Identifier,
    ImportResult,
    NewFloor,
    Plan,
    Revision,
)

Paging = Annotated[Pagination, Depends(pagination)]
RevisionNumber = Annotated[int, Path(ge=1, le=2_147_483_647)]


class RequestLimits:
    """Bound JSON reads, including chunked requests. Keep private responses out of caches."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        remaining = 1024 * 1024

        async def limited() -> Message:
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413)
            return message

        async def private(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, limited, private)


def build(config: Config, *, network: NetworkClient | None = None) -> FastAPI:
    db = Database(config.url)
    directory = Directory(db)
    sessions = Sessions(
        db,
        issuer="floor-catalog",
        audience="floor-catalog-api",
        keys={"primary": config.key},
        active_key="primary",
    )
    logger = structured_logger("floor_catalog")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(db)
            await check_schema(db)
            resources = Dependencies(environment=config.environment, database=db)
            if config.source:
                client: NetworkClient
                if network is None:
                    client = await stack.enter_async_context(
                        HTTPClient(
                            config.source.origin,
                            propagate_trace=True,
                            timeout=8,
                            retries=0,
                            on_response=check_size,
                        )
                    )
                else:
                    client = network
                resources = Dependencies(
                    environment=config.environment, database=db, network=client
                )
            app.state.resources = resources
            logger.info(
                "Catalog ready", extra={"fields": {"environment": config.environment.value}}
            )
            yield

    app = create_app(
        "Floor Catalog",
        version="0.4.0",
        lifespan=lifespan,
        docs=not config.environment.is_production,
    )
    app.add_middleware(RequestLimits)
    app.include_router(auth_router(sessions, directory))

    def authorized(
        permission: str, *, scoped: bool = True
    ) -> Callable[..., AsyncIterator[Catalog]]:
        guard = require_session(
            sessions, policy=policy, permission=permission, tenant_path="tenant" if scoped else None
        )

        async def bind(
            request: Request, session: Annotated[Session, Depends(guard)]
        ) -> AsyncIterator[Catalog]:
            principal = session.principal
            account = await directory.lookup(principal.tenant, principal.subject)
            if account is None or not account.active or account.principal != principal:
                raise AuthenticationError("Inactive account")
            with scope(request.app.state.resources):
                try:
                    yield Catalog(db, principal)
                except Missing:
                    raise APIError(404, "not_found", "Floor or plan not found.") from None
                except Conflict as exc:
                    raise APIError(409, "conflict", str(exc)) from None

        return bind

    async def tenant_parameter(tenant: Identifier) -> None:
        """Expose and validate the parameter also checked by the session guard."""

    read = authorized("read")
    edit = authorized("edit")
    manage = authorized("manage")
    routes = versioned_router(prefix="/organizations/{tenant}")
    routes.dependencies.append(Depends(tenant_parameter))
    routes.responses.update({code: {"model": ErrorResponse} for code in (409, 413, 502, 503)})

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        try:
            async with db.transaction() as tx:
                await tx.connection.execute(sa.text("SELECT 1 FROM catalog_floors LIMIT 1"))
        except (sa.exc.SQLAlchemyError, OSError, TimeoutError):
            raise APIError(503, "unavailable", "Database unavailable.") from None
        return {"status": "ready"}

    @routes.get("/floors")
    async def list_floors(
        catalog: Annotated[Catalog, Depends(read)], params: Paging
    ) -> Envelope[Page[FloorView]]:
        return Envelope(data=await catalog.list_floors(params, archived=False))

    @routes.get("/archive")
    async def list_archive(
        catalog: Annotated[Catalog, Depends(manage)], params: Paging
    ) -> Envelope[Page[FloorView]]:
        return Envelope(data=await catalog.list_floors(params, archived=True))

    @routes.post("/floors", status_code=201)
    async def create_floor(
        body: NewFloor, catalog: Annotated[Catalog, Depends(edit)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.create(body))

    @routes.get("/floors/{floor_id}")
    async def read_floor(
        floor_id: Identifier, catalog: Annotated[Catalog, Depends(read)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.get(floor_id))

    @routes.put("/floors/{floor_id}")
    async def edit_floor(
        floor_id: Identifier, body: EditFloor, catalog: Annotated[Catalog, Depends(edit)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.edit(floor_id, body))

    @routes.post("/floors/{floor_id}/archive")
    async def archive_floor(
        floor_id: Identifier, body: Change, catalog: Annotated[Catalog, Depends(manage)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.archive(floor_id, body.version))

    @routes.post("/floors/{floor_id}/restore")
    async def restore_floor(
        floor_id: Identifier, body: Change, catalog: Annotated[Catalog, Depends(manage)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.archive(floor_id, body.version, restore=True))

    @routes.post("/floors/{floor_id}/revisions", status_code=201)
    async def save_draft(
        floor_id: Identifier, body: Draft, catalog: Annotated[Catalog, Depends(edit)]
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.draft(floor_id, body))

    @routes.get("/floors/{floor_id}/revisions")
    async def revisions(
        floor_id: Identifier, params: Paging, catalog: Annotated[Catalog, Depends(edit)]
    ) -> Envelope[Page[Revision]]:
        return Envelope(data=await catalog.history(floor_id, params))

    @routes.get("/floors/{floor_id}/revisions/{revision}")
    async def read_revision(
        floor_id: Identifier, revision: RevisionNumber, catalog: Annotated[Catalog, Depends(edit)]
    ) -> Envelope[Plan]:
        return Envelope(data=await catalog.plan(floor_id, revision))

    @routes.post("/floors/{floor_id}/revisions/{revision}/publish")
    async def publish(
        floor_id: Identifier,
        revision: RevisionNumber,
        body: Change,
        catalog: Annotated[Catalog, Depends(manage)],
    ) -> Envelope[FloorView]:
        return Envelope(data=await catalog.publish(floor_id, body.version, revision))

    @routes.get("/floors/{floor_id}/plan")
    async def published_plan(
        floor_id: Identifier, catalog: Annotated[Catalog, Depends(read)]
    ) -> Envelope[Plan]:
        return Envelope(data=await catalog.plan(floor_id))

    @routes.post("/imports")
    async def import_floors(catalog: Annotated[Catalog, Depends(manage)]) -> Envelope[ImportResult]:
        result = await pull(catalog, config.source)
        logger.info("Metadata imported", extra={"fields": result.model_dump()})
        return Envelope(data=result)

    @app.get("/api/v1/snapshot")
    async def export_metadata(
        catalog: Annotated[Catalog, Depends(authorized("read", scoped=False))],
    ) -> Snapshot:
        return Snapshot(
            organization=Organization(id=catalog.tenant, name=catalog.tenant),
            floors=await catalog.snapshot(),
        )

    app.include_router(routes)
    return app
