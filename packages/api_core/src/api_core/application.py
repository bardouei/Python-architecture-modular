"""Build FastAPI services with consistent errors and task-local request tracing."""

import logging
from typing import Any
from uuid import uuid4

from auth_core import AuthenticationError, Forbidden
from base_core.observability import trace
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Lifespan, Message, Receive, Scope, Send

from .contracts import APIError, ErrorDetail, ErrorResponse


def versioned_router(version: int = 1, *, prefix: str = "") -> APIRouter:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("Expected a positive major version")
    if prefix and (not prefix.startswith("/") or prefix.startswith("//") or prefix.endswith("/")):
        raise ValueError("Invalid resource prefix")
    errors: dict[int | str, dict[str, Any]] = {
        code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 422, 429, 500)
    }
    return APIRouter(prefix=f"/api/v{version}{prefix}", responses=errors)


def _error(
    request: Request,
    status: int,
    code: str,
    message: str,
    *,
    fields: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    result = ErrorResponse(
        request_id=request.state.request_id,
        error=ErrorDetail(code=code, message=message, fields=fields or []),
    )
    return JSONResponse(
        result.model_dump(),
        status_code=status,
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


class RequestContext:
    def __init__(self, app: ASGIApp, *, trust_trace: bool = False):
        self.app = app
        self.trust_trace = trust_trace

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope = dict(scope)
        scope["state"] = {**scope.get("state", {}), "request_id": request_id}
        parent = Headers(scope=scope).get("traceparent", "") if self.trust_trace else ""
        with trace("http.server", parent=parent) as span:
            sent = False

            async def wrapped(message: Message) -> None:
                nonlocal sent
                if message["type"] == "http.response.start":
                    sent = True
                    headers = MutableHeaders(scope=message)
                    headers["X-Request-ID"] = request_id
                    headers["traceparent"] = span.traceparent
                await send(message)

            try:
                await self.app(scope, receive, wrapped)
            except Exception:
                if sent:
                    raise
                logging.getLogger("api_core").error(
                    "Unhandled request error", extra={"fields": {"request_id": request_id}}
                )
                response = _error(Request(scope), 500, "internal_error", "Unexpected service error")
                await response(scope, receive, wrapped)


def create_app(
    title: str,
    *,
    version: str = "1.0.0",
    lifespan: Lifespan[FastAPI] | None = None,
    trust_trace: bool = False,
    docs: bool = True,
) -> FastAPI:
    app = FastAPI(
        title=title,
        version=version,
        lifespan=lifespan,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(RequestContext, trust_trace=trust_trace)

    @app.exception_handler(APIError)
    async def api_error(request: Request, exc: APIError) -> JSONResponse:
        return _error(request, exc.status, exc.code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(map(str, item["loc"])) for item in exc.errors()[:20]]
        return _error(request, 422, "invalid_input", "Request validation failed", fields=fields)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return _error(
            request,
            exc.status_code,
            "http_error",
            "Request failed",
            headers=dict(exc.headers or {}),
        )

    @app.exception_handler(AuthenticationError)
    async def unauthenticated(request: Request, exc: AuthenticationError) -> JSONResponse:
        return _error(
            request,
            401,
            "unauthorized",
            "Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(Forbidden)
    async def denied(request: Request, exc: Forbidden) -> JSONResponse:
        return _error(request, 403, "forbidden", "Permission denied")

    return app
