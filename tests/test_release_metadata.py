from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_validator(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/validate-release-metadata.py", *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )


def test_current_studio_release_has_matching_lockfiles_and_notes(tmp_path: Path) -> None:
    frontend = REPO_ROOT / "apps/studio"
    version = json.loads((frontend / "package.json").read_text())["version"]
    npm_lock = json.loads((frontend / "package-lock.json").read_text())
    assert npm_lock["version"] == npm_lock["packages"][""]["version"] == version
    uv_lock = tomllib.loads((REPO_ROOT / "studio/backend/uv.lock").read_text())
    assert [p["version"] for p in uv_lock["package"] if p["name"] == "relayna-studio"] == [version]
    notes = tmp_path / "notes.md"
    result = run_validator(f"studio-v{version}", "--notes-out", str(notes))
    assert result.returncode == 0, result.stderr
    assert notes.read_text().strip()


@pytest.fixture
def release_checkout(tmp_path: Path) -> Path:
    script = tmp_path / "scripts/validate-release-metadata.py"
    script.parent.mkdir()
    script.write_bytes((REPO_ROOT / "scripts/validate-release-metadata.py").read_bytes())
    backend = tmp_path / "studio/backend"
    backend.mkdir(parents=True)
    (backend / "pyproject.toml").write_text('[project]\nversion = "3.0.1"\ndependencies = ["relayna>=2.3.0"]\n')
    (backend / "uv.lock").write_text('[[package]]\nname = "relayna"\nversion = "2.4.0"\n')
    frontend = tmp_path / "apps/studio"
    frontend.mkdir(parents=True)
    (frontend / "package.json").write_text('{"version":"3.0.1"}')
    (tmp_path / "CHANGELOG.md").write_text("## Studio 3.0.1 - Test\nStudio release notes\n")
    return tmp_path


def test_studio_release_tag_selects_metadata_and_notes(release_checkout: Path) -> None:
    output = release_checkout / "metadata"
    notes = release_checkout / "notes"
    result = run_validator(
        "studio-v3.0.1", "--notes-out", str(notes), "--github-output", str(output), cwd=release_checkout
    )

    assert result.returncode == 0, result.stderr
    assert output.read_text() == "version=3.0.1\n"
    assert notes.read_text() == "Studio release notes\n"


def test_studio_release_checks_both_versions_and_the_sdk_floor(release_checkout: Path) -> None:
    for tag in ("v3.0.1", "sdk-v3.0.1", "studio-v03.0.1"):
        assert "invalid release tag" in run_validator(tag, cwd=release_checkout).stderr
    assert "does not match package version" in run_validator("studio-v3.0.2", cwd=release_checkout).stderr
    frontend = release_checkout / "apps/studio/package.json"
    frontend.write_text('{"version":"3.0.2"}')
    assert "release versions must match" in run_validator("studio-v3.0.1", cwd=release_checkout).stderr
    frontend.write_text('{"version":"3.0.1"}')
    lock = release_checkout / "studio/backend/uv.lock"
    lock.write_text('[[package]]\nname = "relayna"\nversion = "2.2.0"\n')
    assert "requires SDK 2.3.0" in run_validator("studio-v3.0.1", cwd=release_checkout).stderr


def test_studio_release_selects_only_its_artifacts(tmp_path: Path) -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text()
    assert 'tags:\n      - "studio-v*"' in workflow
    assert "needs: prepare" in workflow
    assert "github.event_name == 'push' && github.ref_type == 'tag'" in workflow
    assets_step = workflow.split("      - name: Select release assets\n", 1)[1].split("      - name:", 1)[0]
    script = assets_step.split("        run: |\n", 1)[1]
    output = tmp_path / "assets"
    tag = "studio-v3.0.1"
    subprocess.run(
        ["bash", "-e", "-c", script],
        env={**os.environ, "GITHUB_OUTPUT": str(output), "RELEASE_TAG": tag},
        check=True,
    )
    assert output.read_text().splitlines()[1:-1] == [
        "studio-dist/*.whl",
        f"relayna-studio-backend-{tag}.spdx.json",
        f"relayna-studio-frontend-{tag}.spdx.json",
        "SHA256SUMS",
    ]
