"""Exercise every library README using installed wheels from an isolated interpreter."""

import importlib
import re
import subprocess
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    count = 0
    packages = sorted((root / "packages").glob("*/pyproject.toml"))
    with TemporaryDirectory() as work:
        for path in packages:
            spec = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
            module = importlib.import_module(path.parent.name)
            if version(spec["name"]) != spec["version"] or not module.__file__:
                raise RuntimeError(f"Incorrect installation of {module.__name__}")
            if Path(module.__file__).resolve().is_relative_to(root / "packages"):
                raise RuntimeError("Run against installed wheels in a clean environment.")
            guide = (path.parent / "README.md").read_text(encoding="utf-8")
            snippets = re.findall(r"```python\n(.*?)\n```", guide, re.DOTALL)
            if not snippets:
                raise RuntimeError(f"No example for {module.__name__}")
            for snippet in snippets:
                subprocess.run(
                    [sys.executable, "-I", "-c", snippet], cwd=work, check=True, timeout=90
                )
                count += 1
    print(f"Verified {len(packages)} installed packages and {count} examples.")


if __name__ == "__main__":
    main()
