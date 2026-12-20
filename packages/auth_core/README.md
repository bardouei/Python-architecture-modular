# AuthCore

The `modular-auth-core` distribution provides password verification, bearer access tokens, revocable sessions, role permissions and an OAuth 2.0 authorization-code client. It works independently of FastAPI. It depends on StorageCore and uses its own tables.

## Session flow

```python
import asyncio
import secrets
from auth_core import AccessPolicy, Principal, Sessions, create_auth_schema
from storage_core import Database


async def main():
    async with Database() as db:
        await create_auth_schema(db)
        sessions = Sessions(
            db,
            issuer="offline-demo",
            audience="catalog",
            keys={"demo": secrets.token_bytes(32)},
            active_key="demo",
        )
        user = Principal("account-1", "organization-1", frozenset({"reader"}))
        pair = await sessions.issue(user)
        session = await sessions.authenticate(pair.access_token)
        policy = AccessPolicy({"reader": {"catalog.read"}})
        policy.require(session.principal, "catalog.read", tenant="organization-1")
        fresh = await sessions.refresh(pair.refresh_token)
        await sessions.revoke(await sessions.authenticate(fresh.access_token))


asyncio.run(main())
```

The example uses a temporary database and an ephemeral key. In a deployed service supply stable, random signing keys from a secret manager, separated by issuer and environment. The configured key ring accepts keys of at least 32 bytes. Keep the old verification key until previously issued access tokens have expired. PyJWT validates HS256, the selected key, issuer, audience, required claims and time bounds. The access lifetime defaults to 600 seconds. A database lookup checks server-side session membership on every authenticated request.

The opaque refresh credential is stored as a digest. A successful refresh replaces the session in one transaction without extending the original seven-day maximum lifetime. Only one concurrent refresh can consume a credential. Clients must coordinate refreshes and store the returned pair together. A lost refresh response may require another login. Purge expired records periodically with `sessions.purge_expired()`. Use PostgreSQL or SQLite with RETURNING support.

## Accounts and roles

Implement `Accounts.lookup(tenant, login)` against your account directory. Return an Account with an authoritative Principal and an Argon2id password hash, or None. Use `Passwords.hash`, `authenticate` and `needs_rehash` to manage credentials. The host owns enrollment, password policy, MFA, recovery and rehashing. Never derive roles or tenant membership from a request body. Roles are snapshots of the account at sign-in. Call `revoke_all(subject, tenant=...)` on role changes, account suspension or password resets.

## OAuth

Construct an OAuthProvider with fixed HTTPS endpoints, client ID, exact redirect URI and scopes. Configure a separate callback for each provider. For confidential clients pass a secret for token endpoint HTTP Basic authentication.

1. Generate an unpredictable browser-session binding in the host and protect it in a server-managed session.
2. Redirect to the URL returned by `await client.begin(browser_session)`. The package records an expiring challenge and uses S256 PKCE.
3. On the fixed callback pass the same trusted browser binding, state and code to `await client.exchange(...)`. The transaction consumes that challenge once before contacting the token endpoint.
4. Use the resulting OAuthGrant to call the provider's authorized resource. Map a verified provider identity through your host's account policy before issuing application tokens.

The grant is an OAuth access grant. OpenID Connect discovery, ID-token verification and identity linking are outside this client. Handle provider errors in the host. Never expose the verifier, credentials or grants in logs.

[OAuth security guidance](https://www.rfc-editor.org/rfc/rfc9700.html#section-2.1.1) covers authorization-code binding. [PyJWT API](https://pyjwt.readthedocs.io/en/stable/api.html) describes explicit algorithms and required claims.
