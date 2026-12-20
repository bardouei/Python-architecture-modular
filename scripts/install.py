#!/usr/bin/env python3
"""Install selected workspace packages and their local dependencies into a consumer environment."""

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def projects() -> dict[str, dict[str, Any]]:
    manifests = [*ROOT.glob("packages/*/pyproject.toml"), *ROOT.glob("services/*/pyproject.toml")]
    return {
        p.parent.name: {**tomllib.loads(p.read_text(encoding="utf-8"))["project"], "root": p.parent}
        for p in manifests
    }


def resolve(names: list[str], *, wheels: bool) -> list[str]:
    catalog = projects()
    selected: dict[str, set[str]] = {}
    lookup = {spec["name"]: name for name, spec in catalog.items()}

    def add(name: str, extras: set[str]) -> None:
        if name not in catalog:
            raise ValueError(f"Unknown package {name}")
        info = catalog[name]
        if not extras.issubset(info.get("optional-dependencies", {})):
            raise ValueError(f"Unknown extra for {name}")
        if name in selected:
            selected[name].update(extras)
            return
        selected[name] = extras
        for req in info["dependencies"]:
            match = re.match(r"(modular-[a-z-]+)", req)
            if match:
                add(lookup[match[1]], set())

    for spec in names:
        parsed = re.fullmatch(r"([a-z_]+)(?:\[([a-z0-9_,]+)\])?", spec)
        if not parsed:
            raise ValueError("Use import names, for example storage_core[postgres]")
        add(parsed[1], set(parsed[2].split(",")) if parsed[2] else set())
    result = []
    for name, options in sorted(selected.items()):
        info = catalog[name]
        path = info["root"]
        if wheels:
            directory = ROOT / "dist"
            if path.parent.name == "services":
                directory /= "services"
            path = directory / (
                info["name"].replace("-", "_") + "-" + info["version"] + "-py3-none-any.whl"
            )
            if not path.is_file():
                raise ValueError(f"Build the wheels first. Missing {path.name}")
        suffix = "[" + ",".join(sorted(options)) + "]" if options else ""
        result.append(info["name"] + suffix + " @ " + path.as_uri())
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*", help="Import names with optional extras")
    parser.add_argument("--list", action="store_true", help="Show package names and exit")
    parser.add_argument(
        "--wheels", action="store_true", help="Install artifacts built by scripts/build.sh"
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the local dependency closure")
    args = parser.parse_args()
    if args.list:
        for name, info in sorted(projects().items()):
            print(f"{name:24} {info['description']}")
        return
    if not args.packages:
        parser.error("Choose at least one package or use --list.")
    try:
        requirements = resolve(args.packages, wheels=args.wheels)
    except ValueError as exc:
        parser.error(str(exc))
    if args.dry_run:
        print(*requirements, sep="\n")
        return
    if importlib.util.find_spec("pip") is not None:
        installer = [sys.executable, "-m", "pip", "install"]
    elif shutil.which("uv"):
        installer = ["uv", "pip", "install", "--python", sys.executable]
    else:
        parser.error("Install pip in the target environment or make uv available on PATH.")
    raise SystemExit(subprocess.call([*installer, *requirements]))


if __name__ == "__main__":
    main()
