"""Short access JWTs reference revocable server-side sessions."""

import json
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import uuid4

import jwt
from sqlalchemy import delete, insert, select
from storage_core import Database, Transaction

from .identity import AuthenticationError, Principal
from .tables import challenges, digest, sessions


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int


@dataclass(frozen=True, slots=True)
class Session:
    principal: Principal
    session_id: str = field(repr=False)
    expires_at: int


class Sessions:
    """One trusted issuer and audience per key ring. The signing key is never generated on import."""

    def __init__(
        self,
        database: Database,
        *,
        issuer: str,
        audience: str,
        keys: Mapping[str, bytes],
        active_key: str,
        access_ttl: int = 600,
        session_ttl: int = 604800,
    ):
        if (
            not issuer.strip()
            or not audience.strip()
            or active_key not in keys
            or any(
                not key_id.strip() or not isinstance(secret, bytes) or len(secret) < 32
                for key_id, secret in keys.items()
            )
        ):
            raise ValueError("Issuer, audience and a valid key ring are required")
        if not 0 < access_ttl <= session_ttl:
            raise ValueError("Invalid access or session lifetime")
        self._db = database
        self._issuer = issuer
        self._audience = audience
        self._keys = dict(keys)
        self._active_key = active_key
        self._access_ttl = access_ttl
        self._session_ttl = session_ttl

    def _refresh_digest(self, token: str) -> str:
        return digest(json.dumps([self._issuer, self._audience, token]))

    async def _issue(self, tx: Transaction, principal: Principal, now: int, end: int) -> Tokens:
        sid = uuid4().hex
        refresh = secrets.token_urlsafe(48)
        expiry = min(now + self._access_ttl, end)
        token = jwt.encode(
            {
                "iss": self._issuer,
                "aud": self._audience,
                "sub": principal.subject,
                "tenant": principal.tenant,
                "sid": sid,
                "jti": uuid4().hex,
                "iat": now,
                "nbf": now,
                "exp": expiry,
                "kind": "access",
            },
            self._keys[self._active_key],
            algorithm="HS256",
            headers={"kid": self._active_key, "typ": "at+jwt"},
        )
        await tx.connection.execute(
            insert(sessions).values(
                id=sid,
                subject=principal.subject,
                tenant=principal.tenant,
                roles=sorted(principal.roles),
                refresh_digest=self._refresh_digest(refresh),
                expires=end,
            )
        )
        return Tokens(token, refresh, expiry - now)

    async def issue(self, principal: Principal) -> Tokens:
        async with self._db.transaction() as tx:
            now = int(time.time())
            return await self._issue(tx, principal, now, now + self._session_ttl)

    def _claims(self, token: str) -> tuple[str, str, str]:
        if not token or len(token) > 8192:
            raise AuthenticationError("Invalid token")
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("typ") != "at+jwt" or not isinstance(kid, str) or kid not in self._keys:
                raise AuthenticationError("Invalid token")
            claims = jwt.decode(
                token,
                self._keys[kid],
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={
                    "strict_aud": True,
                    "require": [
                        "iss",
                        "aud",
                        "iat",
                        "nbf",
                        "exp",
                        "jti",
                        "sid",
                        "sub",
                        "tenant",
                        "kind",
                    ],
                },
            )
            if claims["kind"] != "access" or not all(
                isinstance(claims[k], str) and claims[k] for k in ("sid", "sub", "tenant")
            ):
                raise AuthenticationError("Invalid token")
            return claims["sid"], claims["sub"], claims["tenant"]
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as error:
            raise AuthenticationError("Invalid token") from error

    async def authenticate(self, token: str) -> Session:
        sid, subject, tenant = self._claims(token)
        c = sessions.c
        async with self._db.transaction() as tx:
            row = (
                await tx.connection.execute(
                    select(c.roles, c.expires).where(
                        c.id == sid,
                        c.subject == subject,
                        c.tenant == tenant,
                        c.expires > int(time.time()),
                    )
                )
            ).one_or_none()
        if row is None:
            raise AuthenticationError("Inactive session")
        return Session(Principal(subject, tenant, frozenset(row.roles)), sid, row.expires)

    async def refresh(self, refresh_token: str) -> Tokens:
        if not refresh_token or len(refresh_token) > 512:
            raise AuthenticationError("Invalid refresh token")
        c = sessions.c
        async with self._db.transaction() as tx:
            now = int(time.time())
            row = (
                await tx.connection.execute(
                    delete(sessions)
                    .where(c.refresh_digest == self._refresh_digest(refresh_token), c.expires > now)
                    .returning(c.subject, c.tenant, c.roles, c.expires)
                )
            ).one_or_none()
            if row is None:
                raise AuthenticationError("Inactive session")
            return await self._issue(
                tx, Principal(row.subject, row.tenant, frozenset(row.roles)), now, row.expires
            )

    async def revoke(self, session: Session) -> None:
        c = sessions.c
        async with self._db.transaction() as tx:
            await tx.connection.execute(
                delete(sessions).where(
                    c.id == session.session_id,
                    c.tenant == session.principal.tenant,
                    c.subject == session.principal.subject,
                )
            )

    async def revoke_all(self, subject: str, *, tenant: str) -> None:
        async with self._db.transaction() as tx:
            await tx.connection.execute(
                delete(sessions).where(sessions.c.subject == subject, sessions.c.tenant == tenant)
            )

    async def purge_expired(self) -> None:
        now = int(time.time())
        async with self._db.transaction() as tx:
            for table in (sessions, challenges):
                await tx.connection.execute(delete(table).where(table.c.expires <= now))
