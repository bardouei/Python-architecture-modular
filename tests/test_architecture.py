"""Protect import boundaries as the workspace grows."""

import ast
import tomllib
from pathlib import Path

import pytest

PACKAGES = Path(__file__).resolve().parents[1] / "packages"
EDGES = {
    "base_core": set(),
    "domain_core": set(),
    "network_core": {"base_core"},
    "storage_core": set(),
    "app_dependencies": {"base_core", "domain_core", "network_core", "storage_core"},
    "api_core": {"base_core", "auth_core"},
    "auth_core": {"storage_core"},
    "testing_core": {"domain_core", "app_dependencies", "storage_core", "network_core"},
    "data_core": set(),
    "ml_core": {"data_core"},
    "vision_core": set(),
    "vector_core": {"storage_core"},
    "ai_core": {"vector_core", "network_core"},
    "security_core": {"storage_core"},
    "task_core": {"storage_core"},
    "event_core": {"base_core"},
    "observability_core": {"base_core"},
    "notification_core": {"network_core"},
    "file_core": {"storage_core"},
    "payment_core": {"storage_core"},
    "search_core": {"network_core"},
    "tenant_core": {"auth_core", "storage_core"},
    "realtime_core": {"event_core", "auth_core"},
}


def test_package_inventory():
    assert {p.parent.name for p in PACKAGES.glob("*/pyproject.toml")} == EDGES.keys()
    for name in EDGES:
        root = PACKAGES / name
        assert (root / "src" / name / "py.typed").exists()
        assert (root / "README.md").is_file()
        assert list((root / "tests").glob("test_*.py"))


@pytest.mark.parametrize("name", EDGES)
def test_edges(name):
    root = PACKAGES / name
    modules = set()
    for file in (root / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module.split(".")[0])
    assert not (modules & {"floor_catalog", "examples", "services"})
    assert (modules & EDGES.keys()) - {name} == EDGES[name]
    spec = tomllib.loads((root / "pyproject.toml").read_text())
    deps = spec["project"]["dependencies"]
    assert {
        pkg
        for pkg in EDGES
        if pkg != name and any(dep.startswith("modular-" + pkg.replace("_", "-")) for dep in deps)
    } == EDGES[name]
