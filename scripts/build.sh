#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -x .venv/bin/uv ]; then PATH="$PWD/.venv/bin:$PATH"; export PATH; fi
uv build --all-packages --wheel --out-dir dist
mkdir -p dist/services
mv dist/floor_catalog-*.whl dist/services/
