import importlib.util
from pathlib import Path

import pytest


def test_minimal_install():
    spec = importlib.util.spec_from_file_location(
        "installer", Path(__file__).resolve().parents[1] / "scripts/install.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    assert len(installer.projects()) == 24

    def names(*args):
        return {r.split(" ")[0] for r in installer.resolve(list(args), wheels=False)}

    assert names("domain_core") == {"modular-domain-core"}
    assert names("ml_core") == {"modular-ml-core", "modular-data-core"}
    assert names("api_core", "storage_core[postgres,redis]") == {
        "modular-api-core",
        "modular-auth-core",
        "modular-base-core",
        "modular-storage-core[postgres,redis]",
    }
    assert "modular-testing-core" not in names("floor_catalog")
    for value in ("bogus", "../unsafe", "storage_core[bad]"):
        with pytest.raises(ValueError):
            names(value)
