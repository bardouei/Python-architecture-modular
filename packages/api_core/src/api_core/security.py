"""FastAPI bindings for the independent authentication package."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from auth_core import (
    AccessPolicy,
    Accounts,
    AuthenticationError,
    Forbidden,
    Passwords,
    Session,
    Sessions,
    Tokens,
)
from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .application import versioned_router
from .limits import SlidingWindow, Throttle, check_throttle

_bearer = HTTPBearer(auto_error=False)
type SessionGuard = Callable[..., Coroutine[Any, Any, Session]]


def require_session(
    sessions: Sessions,
    *,
    policy: AccessPolicy | None = None,
    permission: str | None = None,
    tenant_path: str | None = None,
) -> SessionGuard:
    if (permission is None) != (policy is None):
        raise ValueError("Supply both permission and policy")

    async def resolve(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Session:
        if credentials is None:
            raise AuthenticationError("Missing credentials")
        session = await sessions.authenticate(credentials.credentials)
        tenant = session.principal.tenant
        if tenant_path is not None and request.path_params.get(tenant_path) != tenant:
            raise Forbidden("Tenant mismatch")
        if permission is not None and policy is not None:
            policy.require(session.principal, permission, tenant=tenant)
        return session

    return resolve


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant: str = Field(min_length=1, max_length=160)
    login: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)


class Refresh(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: SecretStr = Field(min_length=1, max_length=512)


class TokenResponse(BaseModel):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    token_type: str = "Bearer"
    expires_in: int


def _tokens(pair: Tokens, response: Response) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return TokenResponse(
        access_token=pair.access_token, refresh_token=pair.refresh_token, expires_in=pair.expires_in
    )


def auth_router(
    sessions: Sessions,
    accounts: Accounts,
    *,
    version: int = 1,
    passwords: Passwords | None = None,
    throttle: Throttle | None = None,
) -> APIRouter:
    router = versioned_router(version, prefix="/auth")
    verifier = passwords or Passwords()
    guard = require_session(sessions)
    limiter = throttle or SlidingWindow()

    @router.post("/login")
    async def login(request: Request, data: Login, response: Response) -> TokenResponse:
        await check_throttle(limiter, request)
        principal = await verifier.authenticate(
            accounts, data.tenant, data.login, data.password.get_secret_value()
        )
        return _tokens(await sessions.issue(principal), response)

    @router.post("/refresh")
    async def refresh(request: Request, data: Refresh, response: Response) -> TokenResponse:
        await check_throttle(limiter, request)
        return _tokens(await sessions.refresh(data.refresh_token.get_secret_value()), response)

    @router.post("/logout", status_code=204)
    async def logout(session: Annotated[Session, Depends(guard)]) -> Response:
        await sessions.revoke(session)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    return router
