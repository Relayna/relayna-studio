"""Exercise the actual release steps without contacting GitHub or a registry."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/release.yml").read_text()


def step_script(name: str) -> str:
    step = WORKFLOW.split(f"      - name: {name}\n", 1)[1].split("      - name:", 1)[0]
    return textwrap.dedent(step.split("        run: |\n", 1)[1])


@pytest.mark.parametrize(
    ("version", "aliases"),
    [("1.9.9", []), ("1.9.10", ["1.9"]), ("1.10.0", ["1.10", "latest"]), ("1.11.0", None)],
)
def test_reruns_do_not_roll_back_shared_aliases(tmp_path: Path, version: str, aliases: list[str] | None) -> None:
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'test "$2" = --paginate || exit 1\n'
        "echo studio-v1.10.0\necho studio-v1.9.10\necho studio-v1.9.9\necho studio-v2.0.0-rc\necho sdk-v3.0.0\n"
    )
    gh.chmod(0o700)
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\nif [ "$3" = inspect ]; then echo digest; else echo "$@"; fi\n')
    docker.chmod(0o700)
    output = tmp_path / "outputs"
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "RELEASE_TAG": f"studio-v{version}",
        "GITHUB_REPOSITORY": "example/studio",
        "GITHUB_OUTPUT": str(output),
    }
    selection = subprocess.run(
        [sys.executable, "-c", step_script("Select current Studio aliases")], cwd=tmp_path, env=env, capture_output=True
    )
    if aliases is None:
        assert b"Release tag missing" in selection.stderr and selection.returncode != 0
        assert not output.exists()
        return
    assert selection.returncode == 0, selection.stderr
    flags = dict(line.split("=") for line in output.read_text().splitlines())
    assert "make_latest: ${{ steps.aliases.outputs.latest }}" in WORKFLOW
    env.update(
        VERSION=version,
        IMAGE_PREFIX="studio",
        PROMOTE_LATEST=flags["latest"],
        PROMOTE_MINOR=flags["minor"],
        FRONTEND_DIGEST="digest",
        BACKEND_DIGEST="digest",
    )
    promoted = subprocess.run(
        ["bash", "-e", "-c", step_script("Promote both checked images")],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert promoted.stdout.splitlines() == [
        "buildx imagetools create --prefer-index=false "
        + " ".join(f"-t studio-{component}:{tag}" for tag in [version, *aliases])
        + f" studio-{component}@digest"
        for component in ("backend", "frontend")
    ]
