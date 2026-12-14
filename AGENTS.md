# Relayna Studio

Studio helps operators investigate and recover tasks. The Python backend
lives in `studio/backend/src/relayna_studio/`, the React client in
`apps/studio/src/` and the local stack in `studio/compose.yaml`.

## What to preserve

- Enforce permissions on the server. Check service capabilities before
  offering recovery. Distinguish missing or stale evidence from a healthy
  zero. Test the denied path as well as the successful action.
- Compare changes with the latest `studio-v*` release. The v1.4.30 freeze
  requires explicit approval for public API additions, removals, signature
  changes and changes to route fields or frontend contracts.
- Never refresh [backend manifests](studio/backend/tests/freeze/) or the
  [frontend manifest](apps/studio/src/test/production-freeze-manifest.json)
  just to pass a test. Explain approved changes and add behavioral coverage.

## Check your work

Run from the repository root. See [Contributing](CONTRIBUTING.md) for setup
and [CI](.github/workflows/ci.yml) for the integration environment.

- Backend uses Python 3.13+ and uv. Run `make -C studio/backend sync`, then
  `make -C studio/backend format-check lint typecheck test`. Run repository
  checks with `uv run --project studio/backend --extra dev pytest tests -q`.
  Use disposable PostgreSQL and Redis. The migration cycle drops schema objects.
- Frontend uses the Node version in `apps/studio/.nvmrc`. Run
  `make -C apps/studio sync` and `make -C apps/studio format-check lint coverage build`.
  Check affected screens on desktop and mobile with synthetic data.
- For docs run `uvx --with mkdocs-material==9.7.7 mkdocs==1.6.1 build --strict`.

Use the [plan template](PLANS.md) for changes that need a migration or handoff.
