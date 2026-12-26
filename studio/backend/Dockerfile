FROM python:3.13-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/

WORKDIR /app/studio/backend

ENV PYTHONDONTWRITEBYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/opt/relayna-studio

RUN apt-get update \
    && apt-get install --yes --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY studio/backend/pyproject.toml studio/backend/uv.lock studio/backend/alembic.ini studio/backend/README.md ./
RUN uv sync --locked --no-dev --no-editable --no-install-project

COPY studio/backend/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV HOME=/home/relayna
ENV RELAYNA_STUDIO_HOST=0.0.0.0
ENV RELAYNA_STUDIO_PORT=8000
ENV PATH=/opt/relayna-studio/bin:$PATH
ENV ALEMBIC_CONFIG=/app/studio-backend/alembic.ini

RUN apt-get update \
    && apt-get upgrade --yes \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/bin/pip* \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && groupadd --system relayna \
    && useradd --system --gid relayna --create-home --home-dir /home/relayna relayna \
    && chown relayna:relayna /app

COPY --from=build /opt/relayna-studio /opt/relayna-studio
COPY --from=build --chown=relayna:relayna /app/studio/backend/alembic.ini /app/studio-backend/alembic.ini
COPY --from=build --chown=relayna:relayna /app/studio/backend/src /app/studio-backend/src

USER relayna

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn relayna_studio.asgi:app --host ${RELAYNA_STUDIO_HOST:-0.0.0.0} --port ${RELAYNA_STUDIO_PORT:-8000}"]
