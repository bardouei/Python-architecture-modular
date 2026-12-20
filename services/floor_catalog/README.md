# Floor Catalog API

A standalone FastAPI backend for teams that maintain floor metadata and static plan revisions. The service owns its database, accounts, API contracts and migrations. It can run entirely on a local machine. It uses seven modular libraries at runtime and TestingCore in development.

## Run locally

From the repository root, synchronize the workspace. The smoke command starts a temporary server on a random loopback port, provisions a temporary account, publishes and reads a plan, then shuts down. It ignores configured databases.

```bash
uv sync --locked --all-packages --all-extras
.venv/bin/floor-catalog smoke
```

For persistent development, start with a new database. Run these commands in one shell. The account command prompts twice for a password of at least 12 characters. Retain the same signing key between restarts to preserve outstanding access tokens.

```bash
export CATALOG_DATABASE_URL="sqlite:///$PWD/catalog.sqlite"
export CATALOG_SIGNING_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/floor-catalog migrate
.venv/bin/floor-catalog add-user --tenant north --login manager --role admin
.venv/bin/floor-catalog serve
```

Open [Swagger UI](http://127.0.0.1:8000/docs). Run `POST /api/v1/auth/login` with the tenant, login and password. Put only the returned access token into the **Authorize** dialog. Use the same tenant in every organization path. The default binding is loopback on port 8000. Override with `serve --host 127.0.0.1 --port 8020`.

For PostgreSQL, supply a dedicated PostgreSQL database URL via `CATALOG_DATABASE_URL` before migrating. Use a secret manager for connection details and the 64 hex digits of `CATALOG_SIGNING_KEY`. The catalog owns its version table, account, floor and plan tables, and AuthCore tables. Run migrations once before starting workers. Startup checks the schema revision. Never point it at a shared application database.

## Publish the first plan

Use the following requests in Swagger UI under `/api/v1/organizations/north`. Each mutation returns a floor with an updated version. A stale version returns 409. Reload and review the current data before retrying.

1. Create a floor with `POST /floors`.

```json
{"id":"lobby","name":"Lobby","location":"West"}
```

2. Save an immutable draft with `POST /floors/lobby/revisions`. Coordinates use metres and the layout needs at least one wall.

```json
{
  "version": 1,
  "geometry": {
    "segments": [
      {"kind":"wall","start":{"x":0,"y":0},"end":{"x":4,"y":0}}
    ]
  }
}
```

3. Publish with `POST /floors/lobby/revisions/1/publish` and body `{"version":2}`.
4. Read `GET /floors/lobby/plan`. A later draft leaves this published plan visible until an admin publishes the new revision. History records authors, publishers and UTC Unix timestamps. Publication and version changes share one database transaction.

## Access and operations

Each role includes the preceding role's permissions. Identifiers start with an ASCII letter or digit and use at most 96 letters, digits, underscores or hyphens. They are case sensitive. Authenticated requests use a bearer token. Access tokens last ten minutes. Refresh rotates the session with a seven-day absolute lifetime. Logout revokes it.

| Role | Operations relative to /api/v1/organizations/{tenant} |
|---|---|
| viewer | GET /floors, /floors/{id} and /floors/{id}/plan |
| editor | POST /floors, PUT /floors/{id}, GET and POST /floors/{id}/revisions, GET /floors/{id}/revisions/{revision} |
| admin | POST /floors/{id}/revisions/{revision}/publish, /floors/{id}/archive, /floors/{id}/restore and /imports, GET /archive |

Lists accept page and size, starting at page 1 with a maximum size of 100. Archive and restore accept the current version and preserve history. The edit body requires version, name and location. The JSON request limit is 1 MiB. All responses disable caching. Errors include a request identifier.

- Use `POST /api/v1/auth/refresh` with `{"refresh_token":"..."}` or `POST /api/v1/auth/logout` with the bearer header.
- To disable a login and revoke sessions, run `floor-catalog disable-user --tenant north --login manager`. Provision a replacement administrator before retiring the last one.
- Health checks are `/health/live` and `/health/ready`. Production mode with `APP_ENV=production` disables the OpenAPI and documentation routes. Terminate TLS at your gateway. The built-in login throttle is per process and uses the direct peer address. Configure shared ingress limits for multiple workers. Back up the database before upgrades.

## Optional read-only metadata exchange

An authenticated `GET /api/v1/snapshot` returns the caller's active floor metadata in a snapshot. The organization name defaults to its ID. No map files are exported. At most 500 floors fit in a snapshot.

To allow an administrator to import from another compatible deployment, set `CATALOG_SOURCE_ORIGIN` to an HTTPS origin, `CATALOG_SOURCE_TENANT` to one tenant ID and `CATALOG_SOURCE_TOKEN` to a read-only bearer credential. All three are required. The server reads the fixed path above. It requests an uncompressed response with a declared length up to 1 MiB. The source must accept bearer authentication. Rotate the source credential before expiry.

`POST /api/v1/organizations/{tenant}/imports` checks the organization and all rows before one atomic insert. Duplicate input IDs or invalid payloads fail the batch. Existing IDs, including archived ones, remain untouched. Repeating an import is safe. With no source configured this operation returns 503. All other operations work offline.

## Install from built wheels

Run from the extracted repository in a clean Python 3.12+ environment using Bash or Zsh. The service wheel includes its Alembic revisions. The local development tools and TestingCore are unnecessary at runtime.

```bash
python -m pip install dist/services/floor_catalog-*.whl \
  dist/modular_{api_core,auth_core,base_core,domain_core,storage_core,network_core,app_dependencies}-*.whl
floor-catalog smoke
```
