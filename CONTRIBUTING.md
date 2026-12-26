# Contributing to Relayna Studio

Use Python 3.13 or later with uv for the backend and the version in
`apps/studio/.nvmrc` for the frontend.

```bash
make -C studio/backend sync
# For integration tests, set the two disposable test URLs described below first.
make -C studio/backend test-db-upgrade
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

For a responsive layout check, open a local Studio screen with **synthetic data**
in Playwright CLI. Once the screen is ready, run both captures in the same
session from the repository root. Use the same session flag if you named it.

```bash
mkdir -p output/playwright
playwright-cli run-code --filename scripts/studio-viewports.js
```

Review both PNGs in `output/playwright/`. The command also reports horizontal
overflow in CSS pixels at 1440 × 960 and 390 × 844. Investigate any positive
value. It restores the original viewport when the session has a fixed size.

For backend integration tests and `make -C studio/backend coverage`, configure
disposable PostgreSQL 16 and Redis 7 using `RELAYNA_STUDIO_TEST_DATABASE_URL`
and `RELAYNA_STUDIO_TEST_REDIS_URL`. See the
[backend documentation](docs/studio-backend.md) for local setup.

CI runs on pull requests, pushes to main, and tags. To check a branch before
opening a PR, choose **Run workflow** on the CI workflow and select the branch.
Pushing a new revision to an open PR cancels its superseded CI run.
