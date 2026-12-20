# Verification

Use Python 3.12 and uv at the workspace root.

```bash
uv sync --locked --all-packages --all-extras
./scripts/check.sh -q
.venv/bin/python -m pytest packages/ml_core -q
.venv/bin/python -m pytest -m "not integration" -q
./scripts/build.sh
```

The check script verifies the lockfile, Ruff lint and formatting, strict mypy on source, examples and scripts, pytest statement coverage and four runnable examples. Architecture tests compare the package manifests with imports, reject dependencies on example applications and check the package inventory. Each library has a test directory.

## Disposable services

External tests skip when their environment variables are absent. Point the following only at isolated test instances.

```bash
export MODULAR_TEST_POSTGRES='postgresql://modular_test:local_ci_only@localhost:5432/modular_test'
export CATALOG_TEST_POSTGRES_ADMIN="$MODULAR_TEST_POSTGRES"
export MODULAR_TEST_REDIS='redis://localhost:6379/0'
./scripts/check.sh -q
```

The library suite creates tables in the PostgreSQL test database. The service tests create and drop a uniquely named database per case. The latter connection needs database creation privileges. Redis tests use temporary keys or unique channels. The GitHub Actions workflow provisions PostgreSQL 17 and Redis 7 using CI-only credentials.

## Installed wheels

Use fresh virtual environments. Run these checks after building.

```bash
uv venv .wheel-test
uv pip install --python .wheel-test/bin/python dist/*.whl
.wheel-test/bin/python -I scripts/verify_install.py
uv venv .service-test
.service-test/bin/python scripts/install.py --wheels floor_catalog
.service-test/bin/floor-catalog smoke
```

The first check imports each library and runs every Python block in its README in a separate interpreter. The second runs the service with only runtime dependencies, applies the packaged migrations to temporary SQLite, signs in, publishes a plan and reads it through real loopback HTTP.

## Test boundaries

- PostgreSQL and SQLite exercise concurrent updates, transactions and restart persistence. The service tests cover tenant access, login, refresh, logout, publishing, rollback and archiving.
- Redis tests exercise caching and message delivery. WebSocket tests cover fan-out, disconnects, invalid payloads and access checks.
- Machine learning tests train on synthetic data, validate saved outputs and run a generated ONNX graph through OpenCV. Local text search uses a small fitted corpus. Chat and remote embeddings use a test transport.
- Stripe tests use synthetic signed events and mocked checkout calls. SMTP, SMS, push, Elasticsearch, OAuth exchange, keyring and object provider tests use local doubles or stubs. File tests also use a temporary local object store.
- No live provider credentials are required. Statement coverage does not measure branch coverage, throughput, model quality on real data or deployment readiness.
