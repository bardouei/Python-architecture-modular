# Python Modular Architecture

[![Python packages](https://github.com/bardouei/Python-architecture-modular/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/bardouei/Python-architecture-modular/actions/workflows/check.yml)

[Contributing](CONTRIBUTING.md) · [Change log](CHANGELOG.md)

Build a Python 3.12+ application from 23 independently installable libraries. Start with a single domain contract, add persistence and HTTP as needed, or use the machine learning packages on their own. Each library has its own manifest, typed source, tests and runnable guide.

The [Floor Catalog API](services/floor_catalog/README.md) is a separate reference service. None of the libraries import the service or the examples.

## Start a new project

Clone the repository beside your application. Use the Python interpreter from your application environment to run the installer. This example installs the two local libraries needed for training and their NumPy dependency.

```bash
git clone https://github.com/bardouei/Python-architecture-modular.git
python3.12 -m venv .venv
.venv/bin/python Python-architecture-modular/scripts/install.py ml_core
```

```python
from data_core import Dataset
from ml_core import Classifier

data = Dataset([[-3], [-1], [1], [3]], ["left", "left", "right", "right"])
model, history = Classifier.train(data, epochs=60)
print(model.predict([[2]]))
```

The installer selects local source distributions by import name and resolves their local dependencies. Third-party dependencies come from your package index or cache. Use `--dry-run` to print the local selection, `--list` to see the catalog and `--wheels` after building the repository. No PyPI publication is required.

```bash
CORE=Python-architecture-modular
.venv/bin/python "$CORE/scripts/install.py" --list
.venv/bin/python "$CORE/scripts/install.py" --dry-run api_core 'storage_core[postgres]'
.venv/bin/python "$CORE/scripts/install.py" api_core app_dependencies 'storage_core[postgres]'
```

For reproducible deployments, pin your repository revision and lock the resulting application environment. Keep `testing_core` in your development environment. The optional extras are `storage_core[postgres,redis,keyring,s3]`, `network_core[websocket]` and `payment_core[stripe]`.

## Package guide

### Foundation

| Package | Responsibilities | Local imports |
|---|---|---|
| [base_core](packages/base_core/README.md) | Configuration, tracing, structured logging and shared state | None |
| [domain_core](packages/domain_core/README.md) | Generic use cases, entity repositories, domain events and business rules | None |
| [network_core](packages/network_core/README.md) | Async HTTP, WebSocket, rate limits, retries and circuit breaking | base_core |
| [storage_core](packages/storage_core/README.md) | SQL transactions, typed repositories, object stores and caches | None |
| [app_dependencies](packages/app_dependencies/README.md) | Application and request lifetimes, overrides and dependency injection | base_core, domain_core, network_core, storage_core |

### Backend infrastructure

| Package | Responsibilities | Local imports |
|---|---|---|
| [api_core](packages/api_core/README.md) | FastAPI application factory, versioning, errors, pagination and login routes | base_core, auth_core |
| [auth_core](packages/auth_core/README.md) | Argon2id passwords, revocable JWT sessions, OAuth with PKCE and access policies | storage_core |
| [security_core](packages/security_core/README.md) | Secret resolution, authenticated encryption and access policy | storage_core |
| [task_core](packages/task_core/README.md) | Leased SQL jobs, delayed execution, retries and workers | storage_core |
| [event_core](packages/event_core/README.md) | Async events with local and Redis publish and subscribe brokers | base_core |
| [observability_core](packages/observability_core/README.md) | Prometheus metrics, health checks and distributed traces | base_core |
| [testing_core](packages/testing_core/README.md) | Factories, deterministic doubles, database sandbox and ASGI test client | domain_core, app_dependencies, storage_core, network_core |

### Shared services

| Package | Responsibilities | Local imports |
|---|---|---|
| [notification_core](packages/notification_core/README.md) | SMTP and HTTP notification delivery for email, SMS and push | network_core |
| [file_core](packages/file_core/README.md) | Scoped file catalogs with private local and S3-compatible object storage | storage_core |
| [payment_core](packages/payment_core/README.md) | Hosted checkout, payment and subscription reconciliation | storage_core |
| [search_core](packages/search_core/README.md) | Tenant-specific full-text retrieval with local BM25 and Elasticsearch | network_core |
| [tenant_core](packages/tenant_core/README.md) | Organization membership and tenant-scoped authorization | auth_core, storage_core |
| [realtime_core](packages/realtime_core/README.md) | Authorized WebSocket rooms, fan-out and local presence | event_core, auth_core |

### AI and machine learning

| Package | Responsibilities | Local imports |
|---|---|---|
| [data_core](packages/data_core/README.md) | Supervised datasets, split strategies, preprocessing and batch iteration | None |
| [ml_core](packages/ml_core/README.md) | Train, evaluate and persist small neural classifiers | data_core |
| [vision_core](packages/vision_core/README.md) | OpenCV image processing, segmentation and object detection | None |
| [vector_core](packages/vector_core/README.md) | Tenant-isolated exact cosine retrieval on SQLite and PostgreSQL | storage_core |
| [ai_core](packages/ai_core/README.md) | Chat, embeddings and retrieval with source attribution | vector_core, network_core |

## Develop the workspace

From the repository root, install [uv](https://docs.astral.sh/uv/) and synchronize all packages. The lockfile captures the workspace development environment. The installation includes optional integrations and tools used by the tests.

```bash
uv sync --locked --all-packages --all-extras
./scripts/check.sh -q
./scripts/build.sh
```

The build produces 23 library wheels in `dist/` and one reference service wheel in `dist/services/`. See [testing](TESTING.md) for database integration and installed-wheel checks.

## Runnable examples

| Run from the repository root | What it exercises |
|---|---|
| `.venv/bin/python -m examples.workflow` | Authorize a tenant, upload a private file, schedule indexing, publish an event and search |
| `.venv/bin/python -m examples.intelligence` | Segment synthetic images, train and reload a classifier, retrieve an explanation with a source |
| `.venv/bin/python -m examples.catalog` | Validate a simulated HTTP snapshot and cache it in temporary storage |
| `.venv/bin/python -m examples.secure_catalog` | Sign in, retrieve a page, deny a cross-tenant request and revoke the session |
| `.venv/bin/floor-catalog smoke` | Start a temporary loopback HTTP server, save and publish a plan, then shut down |

These examples need no external accounts or private data. For a persistent API, follow the [service setup](services/floor_catalog/README.md). All business-specific geometry lives in that application.

## Storage and deployment

SQLite is useful for local work. PostgreSQL support is available through the storage extra. Packages expose SQLAlchemy metadata or explicit schema initializers. Create a schema only on a fresh, dedicated database and manage later changes with migrations. The [Alembic example](examples/migrations/versions/0001_records.py) covers records and [authentication tables](examples/migrations/versions/0002_auth.py).

```bash
MODULAR_MIGRATION_URL=sqlite:///sample.sqlite .venv/bin/alembic -c examples/alembic.ini upgrade head
```

The reference service has a separate migration history. Do not mix the example and service schemas. A single async task owns each transaction. The consuming application owns authorization, external endpoints, credentials, rate limits, data retention and provider contracts. Run load, failure and provider acceptance tests for your own deployment.
