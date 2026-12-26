# Contributing to Relayna Studio

Use Python 3.13 or later with uv for the backend and the version in
`apps/studio/.nvmrc` for the frontend.

```bash
make -C studio/backend sync
make -C studio/backend format-check
make -C studio/backend lint
make -C studio/backend typecheck
make -C studio/backend test
make -C apps/studio sync
make -C apps/studio format-check
make -C apps/studio lint
make -C apps/studio coverage
make -C apps/studio build
```

Frontend tests use at most two workers by default. When several worktrees
share the host, run `VITEST_MAX_WORKERS=1 make -C apps/studio coverage`.
Set a higher positive worker count on a dedicated machine if needed.

Frontend formatting checks indentation, line endings, and whitespace using
EditorConfig. Oxlint enforces correctness rules. Five rules with existing
violations are configured as warnings.

For backend integration tests and `make -C studio/backend coverage`, configure
disposable PostgreSQL 16 and Redis 7 using `RELAYNA_STUDIO_TEST_DATABASE_URL`
and `RELAYNA_STUDIO_TEST_REDIS_URL`. See the
[backend documentation](docs/studio-backend.md) for local setup.
