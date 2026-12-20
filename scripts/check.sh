#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -x .venv/bin/python ]; then PATH="$PWD/.venv/bin:$PATH"; export PATH; fi
if ! command -v uv >/dev/null 2>&1; then
    echo 'Follow the first-time setup in README.md to install uv.' >&2
    exit 1
fi
uv sync --locked --all-packages --all-extras
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy
for package in packages/*; do
    if [ -f "$package/pyproject.toml" ]; then
        set -- "--cov=$(basename "$package")" "$@"
    fi
done
.venv/bin/python -m pytest --cov=floor_catalog --cov-report=term-missing "$@"
.venv/bin/python -m examples.catalog
.venv/bin/python -m examples.secure_catalog
.venv/bin/python -m examples.workflow
.venv/bin/python -m examples.intelligence
