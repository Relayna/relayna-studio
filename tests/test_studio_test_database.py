import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("target", "steps"),
    [
        ("test-db-upgrade", ["upgrade head"]),
        ("db-migration-cycle", ["upgrade head", "downgrade base", "upgrade head"]),
    ],
)
def test_schema_setup_requires_and_uses_only_the_test_url(tmp_path: Path, target: str, steps: list[str]) -> None:
    # Stand in for Alembic so the guard can be exercised without any database.
    probe = tmp_path / "alembic"
    probe.write_text('#!/bin/sh\necho "$RELAYNA_STUDIO_DATABASE_URL $*"\n')
    probe.chmod(0o700)
    backend = Path(__file__).resolve().parents[1] / "studio" / "backend"
    command = ["make", "-s", f'ALEMBIC="{probe}"', target]
    env = {"PATH": os.environ["PATH"], "RELAYNA_STUDIO_DATABASE_URL": "ambient"}
    denied = subprocess.run(command, cwd=backend, env=env, capture_output=True, text=True)
    assert denied.returncode != 0
    assert "Set RELAYNA_STUDIO_TEST_DATABASE_URL" in denied.stderr
    assert not denied.stdout

    env["RELAYNA_STUDIO_TEST_DATABASE_URL"] = "disposable"
    prepared = subprocess.run(command, cwd=backend, env=env, capture_output=True, text=True, check=True)
    assert prepared.stdout.splitlines() == [f"disposable {step}" for step in steps]


def test_alembic_cli_requires_explicit_database_url() -> None:
    backend = Path(__file__).resolve().parents[1] / "studio" / "backend"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=backend,
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "RELAYNA_STUDIO_DATABASE_URL must be set" in result.stderr
