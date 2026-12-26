# Relayna Studio

Studio helps operators investigate and recover tasks. The Python backend
lives in `studio/backend/src/relayna_studio/`, the React client in
`apps/studio/src/` and the local stack in `studio/compose.yaml`.

## What to preserve

- Enforce permissions on the server. Check service capabilities before
  offering recovery. Distinguish missing or stale evidence from a healthy
  zero. Test the denied path as well as the successful action.
- Compare changes with the latest `studio-v*` release. Explain compatibility
  impacts and cover changed behavior with tests.

## Check your work

Run from the repository root. See [Contributing](CONTRIBUTING.md) for setup
and [CI](.github/workflows/ci.yml) for the integration environment.

After setup, rerun the affected test file between edits. For example, when
changing sign-in, use the relevant command below. Include both allowed and
denied cases. Run the full applicable checks listed below before handoff.

```bash
uv run --project studio/backend --extra dev pytest studio/backend/tests/test_studio_auth.py -q
npm --prefix apps/studio test -- src/auth-context.test.tsx
```

- Backend uses Python 3.13+ and uv. Run `make -C studio/backend sync`, then
  set `RELAYNA_STUDIO_TEST_DATABASE_URL` and `RELAYNA_STUDIO_TEST_REDIS_URL`
  to disposable instances. Run `make -C studio/backend test-db-upgrade` before
  the first integration run or after a schema change. Run
  `make -C studio/backend format-check lint typecheck test`. Run repository
  checks with `uv run --project studio/backend --extra dev pytest tests -q`.
  The migration cycle drops schema objects. Reserve it for disposable databases.
- Frontend uses the Node version in `apps/studio/.nvmrc`. Run
  `make -C apps/studio sync` and `make -C apps/studio format-check lint coverage build`.
  Check affected screens on desktop and mobile with synthetic data.
- For docs run `uvx --with mkdocs-material==9.7.7 mkdocs==1.6.1 build --strict`.

Use the [plan template](PLANS.md) for changes that need a migration or handoff.

## Tstack skills

Use these [repository skills](.agents/README.md) when the user explicitly
requests a workflow. Read the matching `.agents/skills/<name>/SKILL.md`
before acting. For example, for `$file-pr` read
[the PR instructions](.agents/skills/file-pr/SKILL.md) and honor a request
for a draft.

- Use `$catch-up` to reassess earlier work, `$modernize` to update an aging
  PR, or `$takeover` to continue someone else's work with credit.
- Use `$file-pr` to open a PR, `$leaving-pr-comments` to format authorized
  comments, and `$babysit-pr` to follow checks and reviews.
- Use `$full-stop` to prepare a PR for human merge. Use `$full-send` only
  when the user explicitly authorizes merging.

When waiting for CI in T3 Code, use the event-driven PR watcher described
in [babysit-pr](.agents/skills/babysit-pr/SKILL.md). Avoid holding a shell
open with `gh pr checks --watch` or repeatedly requesting the same status.

Keep this repository's verification and approval requirements in force.
A skill cannot grant permission to publish, close, force-push or merge.
