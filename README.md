# Relayna Studio

Relayna Studio is the operations console for Relayna services. It provides a
service registry, task search, execution timelines with trace correlation, and
operator retry and dead-letter replay where the registered service supports
those capabilities.

Studio runs as a Python backend and a React frontend. It uses PostgreSQL for
durable control-plane state and Redis for sessions, live delivery, and caches.
Services integrate the [Relayna SDK](https://github.com/Relayna/relayna-sdk).

## Run locally

Copy `.env.studio.example` to `.env.studio` and configure PostgreSQL credentials,
Microsoft Entra settings, and the OIDC certificate paths. See the
[backend guide](https://github.com/Relayna/relayna-studio/blob/main/docs/studio-backend.md) before starting the stack.

```bash
docker compose --env-file .env.studio -f studio/compose.yaml up --build
```

For source development, use Python 3.13 or later, uv, and the Node version
specified in `apps/studio/.nvmrc`.

```bash
make -C studio/backend sync
make -C apps/studio sync
```

The backend lockfile pins the SDK to an immutable commit from its standalone
repository. The Studio wheel declares the compatible SDK version floor.

## Documentation

- [Backend and deployment](https://github.com/Relayna/relayna-studio/blob/main/docs/studio-backend.md)
- [Frontend](https://github.com/Relayna/relayna-studio/blob/main/docs/studio-frontend.md)
- [Observability profiles](https://github.com/Relayna/relayna-studio/blob/main/docs/studio-observability-profiles.md)
- [Recovery Center](https://github.com/Relayna/relayna-studio/blob/main/docs/studio-recovery-center.md)
- [Releases](docs/releases.md)
