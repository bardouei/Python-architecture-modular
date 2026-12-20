import asyncio
import os
import secrets
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from auth_core import (
    AccessPolicy,
    Account,
    AuthenticationError,
    Forbidden,
    OAuthClient,
    OAuthProvider,
    Passwords,
    Principal,
    Sessions,
    Tokens,
    create_auth_schema,
)
from storage_core import Database

USER = Principal("id", "org", frozenset({"staff"}))


async def test_passwords_and_policy():
    passwords = Passwords()
    encoded = await passwords.hash("fixture password")
    assert not passwords.needs_rehash(encoded)
    assert await passwords.verify(encoded, "fixture password")
    assert not await passwords.verify(encoded, "wrong")
    assert not await passwords.verify("invalid", "abc")
    with pytest.raises(ValueError):
        await passwords.hash("")

    class Directory:
        async def lookup(self, tenant, login):
            return (
                Account(USER, encoded, active=login != "disabled") if login != "missing" else None
            )

    for tenant, name in [("org", "disabled"), ("org", "missing"), ("other", "staff")]:
        with pytest.raises(AuthenticationError):
            await passwords.authenticate(Directory(), tenant, name, "fixture password")
    principal = await passwords.authenticate(Directory(), "org", "staff", "fixture password")
    policy = AccessPolicy({"staff": {"view"}})
    policy.require(principal, "view", tenant="org")
    with pytest.raises(Forbidden):
        policy.require(principal, "view", tenant="other")
    with pytest.raises(Forbidden):
        policy.require(principal, "update", tenant="org")


async def exercise_sessions(db):
    await create_auth_schema(db)
    keys = {"one": secrets.token_bytes(32), "two": secrets.token_bytes(32)}
    namespace = uuid4().hex
    sessions = Sessions(db, issuer=namespace, audience="catalog", keys=keys, active_key="one")
    rotated = Sessions(db, issuer=namespace, audience="catalog", keys=keys, active_key="two")
    other = Sessions(db, issuer=namespace, audience="app", keys=keys, active_key="two")
    tokens = await sessions.issue(USER)
    assert tokens.refresh_token not in repr(tokens)
    assert (await rotated.authenticate(tokens.access_token)).principal == USER
    with pytest.raises(AuthenticationError):
        await other.authenticate(tokens.access_token)
    with pytest.raises(AuthenticationError):
        await other.refresh(tokens.refresh_token)
    results = await asyncio.gather(
        *(sessions.refresh(tokens.refresh_token) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(t, AuthenticationError) for t in results) == 1
    fresh = next(t for t in results if isinstance(t, Tokens))
    with pytest.raises(AuthenticationError):
        await sessions.authenticate(tokens.access_token)
    with pytest.raises(AuthenticationError):
        await sessions.refresh(tokens.refresh_token)
    await sessions.revoke(await sessions.authenticate(fresh.access_token))
    with pytest.raises(AuthenticationError):
        await sessions.refresh(fresh.refresh_token)
    again = await sessions.issue(USER)
    await sessions.revoke_all(USER.subject, tenant=USER.tenant)
    with pytest.raises(AuthenticationError):
        await sessions.authenticate(again.access_token)
    await sessions.purge_expired()


async def test_sessions_sqlite(modular_sandbox):
    await exercise_sessions(modular_sandbox.database)


@pytest.mark.integration
async def test_sessions_postgres():
    if not (url := os.getenv("MODULAR_TEST_POSTGRES")):
        pytest.skip("Set MODULAR_TEST_POSTGRES to a disposable database")
    async with Database(url) as db:
        await exercise_sessions(db)


async def test_token_claims(modular_sandbox):
    db = modular_sandbox.database
    with pytest.raises(ValueError):
        Sessions(db, issuer="example", audience="app", keys={"one": b"short"}, active_key="one")
    await create_auth_schema(db)
    key = secrets.token_bytes(32)
    sessions = Sessions(db, issuer="example", audience="app", keys={"one": key}, active_key="one")
    pair = await sessions.issue(USER)
    claims = jwt.decode(pair.access_token, key, algorithms=["HS256"], audience="app")
    for patch in ({"exp": 1}, {"kind": "other"}, {"iss": "other"}, {"tenant": "other"}):
        token = jwt.encode(
            {**claims, **patch}, key, algorithm="HS256", headers={"kid": "one", "typ": "at+jwt"}
        )
        with pytest.raises(AuthenticationError):
            await sessions.authenticate(token)
    for invalid in ("", "broken", pair.refresh_token):
        with pytest.raises(AuthenticationError):
            await sessions.authenticate(invalid)


@pytest.mark.parametrize("secret", [None, "fixture"])
async def test_oauth_pkce(secret, modular_sandbox):
    from authlib.oauth2.rfc7636 import create_s256_code_challenge

    db = modular_sandbox.database
    await create_auth_schema(db)
    p = OAuthProvider(
        "client",
        "https://sso.invalid/start",
        "https://sso.invalid/token",
        "https://app.invalid/cb",
        ("reports",),
        secret,
    )
    calls = []

    def handler(req):
        calls.append(req)
        data = parse_qs(req.content.decode())
        assert data["code"] == ["one"]
        assert create_s256_code_challenge(data["code_verifier"][0]) == query["code_challenge"][0]
        if secret:
            assert req.headers["authorization"].startswith("Basic ")
        else:
            assert data["client_id"] == ["client"]
        return httpx.Response(200, json={"access_token": "example", "token_type": "Bearer"})

    client = OAuthClient(db, p, transport=httpx.MockTransport(handler))
    query = parse_qs(urlsplit(await client.begin("first")).query)
    assert query["code_challenge_method"] == ["S256"] and "code_verifier" not in query
    state = query["state"][0]
    with pytest.raises(AuthenticationError):
        await client.exchange(browser_session="second", state=state, code="one")
    result = await client.exchange(browser_session="first", state=state, code="one")
    assert result.access_token == "example" and "example" not in repr(result)
    with pytest.raises(AuthenticationError):
        await client.exchange(browser_session="first", state=state, code="one")
    assert len(calls) == 1


async def test_invalid_identity_and_settings(modular_sandbox):
    db = modular_sandbox.database
    with pytest.raises(ValueError):
        Principal("", "org", frozenset())
    with pytest.raises(ValueError):
        Principal("id", "org", frozenset({" "}))
    with pytest.raises(ValueError):
        Passwords(parallel_jobs=0)
    assert not await Passwords().verify("invalid", "")
    kwargs = {
        "issuer": "auth",
        "audience": "org",
        "keys": {"one": secrets.token_bytes(32)},
        "active_key": "one",
    }
    with pytest.raises(ValueError):
        Sessions(db, access_ttl=90, session_ttl=30, **kwargs)
    sessions = Sessions(db, **kwargs)
    with pytest.raises(AuthenticationError):
        await sessions.refresh("")
    with pytest.raises(AuthenticationError):
        await sessions.authenticate(
            jwt.encode({"sub": "one"}, secrets.token_bytes(32), algorithm="HS256")
        )


async def test_oauth_errors_and_expiry(modular_sandbox):
    from auth_core.tables import challenges
    from sqlalchemy import update

    db = modular_sandbox.database
    await create_auth_schema(db)
    args = ("https://auth.invalid/token", "https://app.invalid/callback", ("read",))
    for client_id, endpoint in [
        ("", "https://example.invalid"),
        ("client", "http://example.invalid"),
    ]:
        with pytest.raises(ValueError):
            OAuthProvider(client_id, endpoint, *args)
    config = OAuthProvider("client", "https://sso.invalid/start", *args)
    responses = iter(
        [
            httpx.Response(400),
            httpx.Response(200, content=b"oops"),
            httpx.Response(200, json={"access_token": "wrong"}),
        ]
    )
    client = OAuthClient(db, config, transport=httpx.MockTransport(lambda req: next(responses)))
    with pytest.raises(AuthenticationError):
        await client.begin("")
    with pytest.raises(AuthenticationError):
        await client.exchange(browser_session="demo", state="missing", code="")
    for _ in range(3):
        state = parse_qs(urlsplit(await client.begin("demo")).query)["state"][0]
        with pytest.raises(AuthenticationError):
            await client.exchange(browser_session="demo", state=state, code="one")
        with pytest.raises(AuthenticationError):
            await client.exchange(browser_session="demo", state=state, code="one")
    state = parse_qs(urlsplit(await client.begin("demo")).query)["state"][0]
    async with db.transaction() as tx:
        await tx.connection.execute(update(challenges).values(expires=1))
    with pytest.raises(AuthenticationError):
        await client.exchange(browser_session="demo", state=state, code="one")
