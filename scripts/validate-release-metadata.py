#!/usr/bin/env python3
"""Validate release version metadata across Relayna packages."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SEMVER = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
TAG_RE = re.compile(rf"studio-v(?P<version>{SEMVER})")


def read_project(path: str) -> dict:
    with (REPO_ROOT / path).open("rb") as file:
        return tomllib.load(file)["project"]


def validate_semver(name: str, version: str) -> str:
    if not isinstance(version, str) or not re.fullmatch(SEMVER, version):
        raise ValueError(f"{name} version {version!r} is not strict MAJOR.MINOR.PATCH SemVer")
    return version


def version_tuple(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def validate_versions() -> str:
    with (REPO_ROOT / "studio/backend/uv.lock").open("rb") as file:
        locked_packages = tomllib.load(file)["package"]
    sdk_versions = {package["version"] for package in locked_packages if package["name"] == "relayna"}
    if len(sdk_versions) != 1:
        raise ValueError("Studio requires a single locked SDK version")
    sdk = validate_semver("sdk", sdk_versions.pop())

    backend = read_project("studio/backend/pyproject.toml")
    versions = {
        "studio_backend": validate_semver("studio_backend", backend["version"]),
        "studio_frontend": validate_semver(
            "studio_frontend", json.loads((REPO_ROOT / "apps/studio/package.json").read_text())["version"]
        ),
    }
    if len(set(versions.values())) != 1:
        formatted = ", ".join(f"{name}={version}" for name, version in versions.items())
        raise ValueError(f"release versions must match: {formatted}")

    floors = [
        match["version"]
        for dependency in backend["dependencies"]
        if (match := re.fullmatch(rf"relayna\s*>=\s*(?P<version>{SEMVER})", dependency, re.IGNORECASE))
    ]
    if len(floors) != 1:
        raise ValueError("Studio requires an explicit 'relayna>=MAJOR.MINOR.PATCH' dependency")
    if version_tuple(sdk) < version_tuple(floors[0]):
        raise ValueError(f"Studio requires SDK {floors[0]} or newer, but the locked SDK is {sdk}")
    return versions["studio_backend"]


def write_release_notes(version: str, destination: Path) -> None:
    prefix = "Studio "
    heading = f"## {prefix}{version} -"
    lines: list[str] = []
    capture = False
    for line in (REPO_ROOT / "CHANGELOG.md").read_text().splitlines():
        if line.startswith("## "):
            if capture:
                break
            capture = line.startswith(heading)
        elif capture:
            lines.append(line)
    text = "\n".join(lines).strip()
    if not text:
        raise ValueError(f"Unable to find CHANGELOG section for {prefix}{version}")
    destination.write_text(text + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", nargs="?", help="studio-vX.Y.Z")
    parser.add_argument("--component", choices=["studio"])
    parser.add_argument("--notes-out", type=Path)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()

    expected_version = None
    if args.tag is not None:
        tag = TAG_RE.fullmatch(args.tag)
        if tag is None:
            raise ValueError(f"invalid release tag {args.tag!r}; expected studio-vX.Y.Z")
        expected_version = tag["version"]
    version = validate_versions()
    if expected_version is not None and expected_version != version:
        raise ValueError(f"release tag {args.tag!r} does not match package version {version!r}")

    if args.notes_out:
        write_release_notes(version, args.notes_out)
    if args.github_output:
        with args.github_output.open("a") as output:
            print(f"version={version}", file=output)
    print(f"release metadata ok: studio-v{version}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
