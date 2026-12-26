from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_frontend_nginx_template_preserves_single_origin_routing() -> None:
    template = (REPO_ROOT / "apps/studio/nginx/default.conf.template").read_text()

    assert "location /studio/" in template
    assert "proxy_pass http://${STUDIO_BACKEND_UPSTREAM};" in template
    assert "try_files $uri $uri/ /index.html;" in template


def test_frontend_gzip_is_confined_to_public_static_files() -> None:
    template = (REPO_ROOT / "apps/studio/nginx/default.conf.template").read_text()
    static = re.search(r"location / \{(.*?)\n    \}", template, re.DOTALL)
    assert static is not None
    policy = static.group(1)
    assert "gzip on;" in policy
    assert "gzip_vary on;" in policy
    assert "gzip_min_length 1024;" in policy
    assert "gzip_types application/javascript text/css image/svg+xml;" in policy
    assert "proxy_pass" not in policy
    assert template.count("gzip on;") == 1


def test_frontend_managed_upload_limits_are_scoped_and_allow_multipart_overhead() -> None:
    template = (REPO_ROOT / "apps/studio/nginx/default.conf.template").read_text()
    upload = re.search(
        r"location ~ \^/studio/services/\[\^/\]\+/load-tests/chamber/uploads\$ \{(.*?)\n    \}", template, re.DOTALL
    )
    assert upload is not None
    policy = upload.group(1)
    assert "client_max_body_size 129m;" in policy
    assert "proxy_read_timeout 300;" in policy
    assert "proxy_send_timeout 240;" in policy
    assert template.count("client_max_body_size") == 1


def test_dockerfiles_exist_for_backend_and_frontend_images() -> None:
    assert (REPO_ROOT / "studio/backend/Dockerfile").is_file()
    assert (REPO_ROOT / "apps/studio/Dockerfile").is_file()


def test_backend_image_and_compose_ship_migrations_and_hybrid_dependencies() -> None:
    dockerfile = (REPO_ROOT / "studio/backend/Dockerfile").read_text()
    compose = (REPO_ROOT / "studio/compose.yaml").read_text()
    assert "uv sync --locked --no-dev --no-editable" in dockerfile
    assert "ALEMBIC_CONFIG=/app/studio-backend/alembic.ini" in dockerfile
    assert "COPY --from=build --chown=relayna:relayna /app/studio/backend/src /app/studio-backend/src" in dockerfile
    assert "postgres:16-alpine" in compose
    assert "redis:7-alpine" in compose
    assert "  migrate:" not in compose
    assert "      postgres:\n        condition: service_healthy" in compose
    assert "http://127.0.0.1:8000/readyz" in compose


def test_backend_image_reuses_dependencies_and_os_setup_after_source_edits() -> None:
    dockerfile = (REPO_ROOT / "studio/backend/Dockerfile").read_text()
    build, runtime = dockerfile.split(" AS runtime\n", 1)
    sync = "RUN uv sync --locked --no-dev --no-editable"
    assert build.index("studio/backend/uv.lock") < build.index(sync + " --no-install-project")
    assert (
        build.index(sync + " --no-install-project") < build.index("COPY studio/backend/src") < build.index(sync + "\n")
    )
    assert runtime.index("apt-get upgrade") < runtime.index("COPY --from=build") < runtime.index("USER relayna")


def test_backend_uses_the_locked_standalone_sdk() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "studio/backend/pyproject.toml").read_text())
    source = pyproject["tool"]["uv"]["sources"]["relayna"]
    assert source["git"] == "https://github.com/Relayna/relayna-sdk.git"
    assert re.fullmatch(r"[a-f0-9]{40}", source["rev"])

    lock = tomllib.loads((REPO_ROOT / "studio/backend/uv.lock").read_text())
    sdk = next(package for package in lock["package"] if package["name"] == "relayna")
    sdk_url = sdk["source"]["git"]
    assert sdk_url.startswith(source["git"] + "?")
    assert sdk_url.endswith("#" + source["rev"])
    assert any(dependency.startswith("relayna>=") for dependency in pyproject["project"]["dependencies"])


def test_backend_docker_documentation_mounts_local_oidc_credentials() -> None:
    documentation = (REPO_ROOT / "docs/studio-backend.md").read_text()

    assert "docker run --rm --network host" in documentation
    assert "dst=/run/secrets/relayna-studio-private-key.pem,readonly" in documentation
    assert "dst=/run/secrets/relayna-studio-certificate.pem,readonly" in documentation
    assert "RELAYNA_STUDIO_ENTRA_OIDC_PRIVATE_KEY_PATH=/run/secrets/relayna-studio-private-key.pem" in documentation
    assert "RELAYNA_STUDIO_ENTRA_OIDC_CERTIFICATE_PATH=/run/secrets/relayna-studio-certificate.pem" in documentation
