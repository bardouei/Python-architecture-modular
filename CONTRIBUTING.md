# Contributing

Create a branch from current `main`. Identify the owning library and its consumers in your pull request. Limit imports to declared dependencies. Keep application wiring in the service or examples so reusable packages stay independent.

## Verify a library

Use Python 3.12 and uv at the workspace root.

```sh
uv sync --locked --all-packages --all-extras
.venv/bin/python -m pytest packages/domain_core -q
./scripts/check.sh -q
./scripts/build.sh
```

Replace `domain_core` with the affected package. Cover the public contract and at least one failure case. Update the package guide and typed examples when changing the API. Follow [Testing](TESTING.md) for wheel verification and integration checks. Run database tests against disposable PostgreSQL and Redis instances only. Report which checks were skipped locally.

## Versioning

Each library and the reference service declare a version in their own `pyproject.toml`. When preparing a release, review changed distributions, dependent version constraints and the lockfile together. Document incompatible behavior and migration steps in [Unreleased](CHANGELOG.md#unreleased). For a stable API, use a major version for breaking changes, a minor version for compatible features and a patch version for fixes. Build fresh wheels and verify them in clean environments before publishing.
