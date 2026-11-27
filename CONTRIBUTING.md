# Contributing to Relayna Studio

Use Python 3.13 or later with uv for the backend and the version in
`apps/studio/.nvmrc` for the frontend.

```bash
make -C studio/backend sync
make -C studio/backend lint
make -C studio/backend typecheck
make -C studio/backend test
make -C apps/studio sync
make -C apps/studio coverage
make -C apps/studio build
```

For backend integration tests, configure disposable PostgreSQL 16 and Redis 7
using `RELAYNA_STUDIO_TEST_DATABASE_URL` and `RELAYNA_STUDIO_TEST_REDIS_URL`.
See the [backend documentation](docs/studio-backend.md) for local setup.
