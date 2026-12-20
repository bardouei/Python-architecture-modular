"""OAuth 2.0 authorization-code client. A provider adapter owns identity mapping."""

import json
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from authlib.oauth2.rfc6749.parameters import prepare_grant_uri, prepare_token_request
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from sqlalchemy import delete, insert
from storage_core import Database

from .identity import AuthenticationError
from .tables import challenges, digest


@dataclass(frozen=True, slots=True)
class OAuthProvider:
    client_id: str
    authorize_url: str
    token_url: str
    redirect_uri: str
    scopes: tuple[str, ...]
    client_secret: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.client_id.strip():
            raise ValueError("Missing OAuth client ID")
        for value in (self.authorize_url, self.token_url, self.redirect_uri):
            u = urlsplit(value)
            if u.scheme != "https" or not u.hostname or u.username is not None or u.fragment:
                raise ValueError("OAuth endpoints must be fixed HTTPS URLs")


@dataclass(frozen=True, slots=True)
class OAuthGrant:
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    scope: str | None = None


class OAuthClient:
    def __init__(
        self,
        database: Database,
        provider: OAuthProvider,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._db = database
        self._provider = provider
        self._transport = transport

    def _binding(self, session: str) -> str:
        if not session.strip():
            raise AuthenticationError("Missing browser session")
        p = self._provider
        return digest(
            json.dumps(
                [session, p.client_id, p.authorize_url, p.token_url, p.redirect_uri, p.scopes]
            )
        )

    async def begin(self, browser_session: str) -> str:
        p = self._provider
        verifier = secrets.token_urlsafe(48)
        state = secrets.token_urlsafe(32)
        binding = self._binding(browser_session)
        url = prepare_grant_uri(
            p.authorize_url,
            p.client_id,
            "code",
            redirect_uri=p.redirect_uri,
            scope=list(p.scopes),
            state=state,
            code_challenge=create_s256_code_challenge(verifier),
            code_challenge_method="S256",
        )
        async with self._db.transaction() as tx:
            await tx.connection.execute(
                insert(challenges).values(
                    digest=digest(state),
                    binding=binding,
                    verifier=verifier,
                    expires=int(time.time()) + 300,
                )
            )
        return str(url)

    async def exchange(self, *, browser_session: str, state: str, code: str) -> OAuthGrant:
        if not state or not code or len(state) > 256 or len(code) > 8192:
            raise AuthenticationError("Invalid OAuth callback")
        c = challenges.c
        async with self._db.transaction() as tx:
            verifier = await tx.connection.scalar(
                delete(challenges)
                .where(
                    c.digest == digest(state),
                    c.binding == self._binding(browser_session),
                    c.expires > int(time.time()),
                )
                .returning(c.verifier)
            )
        if not verifier:
            raise AuthenticationError("Expired or unknown OAuth state")
        p = self._provider
        auth = httpx.BasicAuth(p.client_id, p.client_secret) if p.client_secret else None
        body = prepare_token_request(
            "authorization_code",
            redirect_uri=p.redirect_uri,
            code=code,
            code_verifier=verifier,
            **({} if auth else {"client_id": p.client_id}),
        )
        async with httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            timeout=10,
            follow_redirects=False,
            auth=auth,
        ) as client:
            response = await client.post(
                p.token_url,
                content=body,
                headers={
                    "content-type": "application/x-www-form-urlencoded",
                    "accept": "application/json",
                },
            )
        if response.status_code != 200:
            raise AuthenticationError("OAuth exchange failed")
        try:
            grant = response.json()
        except ValueError:
            raise AuthenticationError("Invalid grant") from None
        if (
            not isinstance(grant, dict)
            or str(grant.get("token_type")).casefold() != "bearer"
            or not isinstance(grant.get("access_token"), str)
            or not grant["access_token"].strip()
            or any(k in grant and not isinstance(grant[k], str) for k in ("refresh_token", "scope"))
        ):
            raise AuthenticationError("Invalid grant")
        return OAuthGrant(grant["access_token"], grant.get("refresh_token"), grant.get("scope"))
