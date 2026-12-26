from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def read_workflow(name: str) -> str:
    return (REPO_ROOT / ".github" / "workflows" / name).read_text()


def test_ci_runs_repository_and_dependency_hardening_checks() -> None:
    ci = read_workflow("ci.yml")

    required_snippets = [
        "name: security hardening",
        "make -C studio/backend security",
        "node scripts/audit-dependencies.mjs",
        "aquasecurity/trivy-action@v0.36.0",
        "gitleaks/releases/download/",
        "semgrep scan --config .semgrep.yml --error",
    ]

    for snippet in required_snippets:
        assert snippet in ci


def test_backend_ci_runs_the_full_suite_once_under_coverage() -> None:
    backend = read_workflow("ci.yml").split("  studio-frontend:", 1)[0]
    assert backend.count("run: make -C studio/backend coverage") == 1
    assert "run: make -C studio/backend test" not in backend
    assert backend.index("db-migration-cycle") < backend.index("studio/backend coverage")
    assert backend.index("Install promtool") < backend.index("studio/backend coverage")
    makefile = (REPO_ROOT / "studio/backend/Makefile").read_text()
    coverage = makefile.split("coverage: ##", 1)[1].split(".PHONY:", 1)[0]
    assert "pytest --cov=relayna_studio" in coverage
    assert coverage.strip().endswith(" tests")


def test_ci_scans_studio_images_and_release_checks_precede_promotion() -> None:
    ci = read_workflow("ci.yml")
    for image in ("relayna-studio-backend:latest", "relayna-studio-frontend:latest"):
        assert image in ci

    release = read_workflow("release.yml")
    prepare, publish = release.split("  release:\n", 1)
    assert "packages: write" not in prepare
    for component in ("backend", "frontend"):
        assert f"image-ref: relayna-studio-{component}:release" in prepare
        assert f"relayna-studio-{component}-$RELEASE_TAG.spdx.json" in prepare
        assert f"Attest Studio {component} image provenance" in publish
    assert publish.index("Stage the verified images by digest") < publish.index("cosign sign")
    assert publish.index("cosign sign") < publish.index("Promote both checked images")
    assert publish.index("Attest Studio frontend image provenance") < publish.index("Promote both checked images")
    assert publish.index("Promote both checked images") < publish.index("Create GitHub Release")
    assert "imagetools create --prefer-index=false" in publish
    assert "id-token: write" in publish
    assert "attestations: write" in publish


def test_ci_checks_prs_main_and_tags_and_only_supersedes_pr_revisions() -> None:
    triggers = read_workflow("ci.yml").split("permissions:", 1)[0]

    assert '  push:\n    branches: [main]\n    tags: ["**"]' in triggers
    assert "  pull_request:\n" in triggers
    assert "  workflow_dispatch:\n" in triggers
    assert "group: ci-${{ github.event.pull_request.number || github.run_id }}" in triggers
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in triggers
