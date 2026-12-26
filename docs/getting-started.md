# Start Studio and verify access

Choose the [local tour](operator-tour.md) for a UI walkthrough without credentials.
Use this guide for a **connected** Studio 1.18.2 instance. Run commands from the
root of the Studio checkout in a POSIX shell. For the complete local ecosystem
including a worker, see [Relayna Deploy](https://github.com/Relayna/relayna-deploy).

## Start the standalone stack

You need Docker with Compose v2, Git access to the
[SDK](https://github.com/Relayna/relayna-sdk) for the backend build, and an
approved Microsoft Entra application. The standalone Compose file builds the
frontend and backend and starts PostgreSQL 16 and Redis 7. It does not start a
task service, a worker or an identity provider. The backend runs database
migrations on startup. Use a **new Compose project** for a sandbox. For an
existing installation, [back up first](studio-persistence.md#backup-restore-and-rollback)
and follow the [upgrade guide](releases.md#upgrading-to-studio-1182).

### Prepare the browser origin and credentials

1. Choose one browser origin for the UI and all `/studio/*` calls. Register
   exactly that origin plus `/studio/auth/callback` as a web redirect URI.
   Use HTTPS and a trusted reverse proxy for a real deployment. For local HTTP,
   use only an approved loopback callback. Keep the hostname consistent.
2. Follow the [Entra checklist](studio-entra-deployment-checklist.md) to
   register Studio's public certificate and obtain the matching private key
   through your secret manager. Both PEM files must be readable by the backend
   container. Never reuse the Gateway private key.
3. Make a private copy of the template **outside the checkout**. Keep the same
   shell for the following commands. Store credentials for any persistent
   installation in its secret manager.

```bash
umask 077
settings_dir=$(mktemp -d) || exit 1
settings="$settings_dir/studio.env"
cp .env.studio.example "$settings"
vi "$settings"
```

Replace placeholders before continuing. Compose reads exported shell variables
before values from the file. Use a clean shell without inherited Studio settings.

All of the following keys start with `RELAYNA_STUDIO_`.

- **Local binding.** Set `PORT` to `127.0.0.1:8080` for a loopback sandbox.
  Compose appends `:80`. A bare port publishes on all interfaces by default.
- **Database.** Supply a unique URL-safe random `POSTGRES_PASSWORD`. Compose
  embeds it directly in the internal database URL. The template's host-side
  `DATABASE_URL` and `REDIS_URL` do not select Compose databases.
- **Identity.** Set `ENTRA_APPLICATION_ID`, `ENTRA_TENANT_ID`, `ENTRA_ISSUER`
  and `ENTRA_OIDC_DISCOVERY_URL`. Use the approved tenant and exact issuer.
  The sample loopback address points inside the backend container, so it
  cannot reach an issuer running on the host.
- **Callback.** Set `ENTRA_OIDC_REDIRECT_URI` to the registered callback.
  The template targets Vite port 5173. For approved loopback HTTP on port
  8080 use `http://127.0.0.1:8080/studio/auth/callback` and set
  `SESSION_COOKIE_SECURE` to `false`. Use `true` for HTTPS.
- **Certificate.** Set `ENTRA_OIDC_PRIVATE_KEY_PATH` and
  `ENTRA_OIDC_CERTIFICATE_PATH` to absolute host paths. Compose mounts both
  files read-only.
- **First sign-in.** For a new database set `ENTRA_ADMIN_EMAILS` and
  `ENTRA_ADMIN_OBJECT_IDS` to the first administrator's verified identity.
  After an active admin is stored, remove both bootstrap lists together.

The Compose file passes only the settings declared in its backend
`environment` section. Extra variables in the file alone cannot configure
outbound allowlists, the settings encryption key or shared operator login.
Use the [backend configuration](studio-backend.md#runtime-configuration) in
a deployment that supplies those settings when required. For protected
Bridge services, inject [read credentials](studio-backend.md#read-a-protected-bridge-service)
and any [action grants](studio-backend.md#delegate-portable-task-actions)
only into the backend. The standalone stack omits both by default.

### Check startup

Run the following in the same shell. Use an unused project name and port.
Stop if a command fails. The quiet validation avoids printing resolved secrets.

```bash
studio_compose() {
  docker compose -p studio-sandbox --env-file "$settings" -f studio/compose.yaml "$@"
}
studio_compose config --quiet
studio_compose up --build --wait
studio_compose ps
studio_compose exec -T backend python -c \
  "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/readyz', timeout=3).read().decode())"
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/studio/services
```

Expect PostgreSQL, Redis and the backend to be healthy, the frontend running,
and the backend to return `{"status":"ready"}`. The last command uses the
local binding above. Expect **401** without a session. Nginx proxies
`/studio/*` only. Requesting `/readyz` on the frontend can return the app HTML.

Open the registered browser origin and sign in. An active administrator sees
**Access** and **Services**. A pending member needs approval. A blocked member
must contact the administrator. An empty registry is normal on a fresh database.
Continue to [register a service](operator-tour.md#register-a-service).

To stop this sandbox, use the same shell and project. Named volumes survive
`down`. Keep the private configuration for restart. Changing the password in
the file does not rotate an existing database password.

```bash
studio_compose down
```

## Run from source

Use Python 3.13+, uv, Make, Node.js 24.22.1 and npm. Provide a dedicated
PostgreSQL database and Redis instance. Configure the environment through
your development secret manager using the [backend settings](studio-backend.md#runtime-configuration)
and [Entra instructions](studio-entra-auth.md#required-configuration).
Use a real `RELAYNA_STUDIO_DATABASE_URL` with the `postgresql+asyncpg` driver
and `RELAYNA_STUDIO_REDIS_URL`. Confirm the target is disposable before starting.
For local sign-in testing, the [Gateway development issuer](studio-entra-auth.md#local-development-with-the-gateway-issuer)
uses the Vite callback. A separate [shared operator mode](studio-entra-auth.md#sandbox-operator-login)
is available for isolated sandboxes.

In the first terminal, bind the backend to loopback. Here the port is a
number, unlike the Compose host binding.

```bash
make -C studio/backend sync
RELAYNA_STUDIO_HOST=127.0.0.1 RELAYNA_STUDIO_PORT=8000 make -C studio/backend run
```

In a second terminal, verify readiness before starting Vite.

```bash
curl -fsS http://127.0.0.1:8000/readyz
make -C apps/studio sync
STUDIO_BACKEND_URL=http://127.0.0.1:8000 \
  npm --prefix apps/studio run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open `http://127.0.0.1:5173/`. Sign in and check **Services** as above.
Stop each foreground process with Ctrl+C.

### Optional local registration check

To check the real backend with a synthetic service, use a **disposable source
instance only**. The following steps create a registry record in that instance.
Keep both processes on the same host. Before starting the backend, set
`RELAYNA_STUDIO_CAPABILITY_REFRESH_ALLOWED_NETWORKS=127.0.0.1/32` in its
temporary environment. This allows the backend to contact loopback addresses.
Do not carry this setting into a shared deployment.

In a third terminal at the Studio root, run the bundled mock server.

```bash
python3 scripts/studio_mock_services.py serve --host 127.0.0.1 --port 22176
```

From another shell, check discovery.

```bash
curl -fsS http://127.0.0.1:22176/mock/orders-api/relayna/capabilities
```

Expect `status.latest` and `status.history` in `supported_routes`. In the
signed-in local UI, [register a service](operator-tour.md#connect-a-real-service)
with ID `orders-api`, name `Orders API`, environment `mock`, base URL
`http://127.0.0.1:22176/mock/orders-api` and auth mode `internal_network`.
Refresh and check health. Expect reachable HTTP and fresh capabilities.
Open `http://127.0.0.1:5173/tasks/orders-api/order-1001` for a direct read.
The mock does not advertise an event feed. Registration alone will not
populate indexed Task Search. Use the [local tour](operator-tour.md) for that flow.

For a disposable **operator-mode** instance, you can register and refresh all
three mock services from the command line. This also updates existing records
with the same IDs. Make the instance's `RELAYNA_STUDIO_OPERATOR_TOKEN`
available in the shell and use the backend's actual loopback port.

```bash
python3 scripts/studio_mock_services.py register --use-operator-token \
  --studio-url http://127.0.0.1:8000 --public-host 127.0.0.1 --port 22176
```

The script reads the token only with `--use-operator-token`. For Entra, use the
signed-in UI. Starting with this change, seeding is opt-in. Add `--seed` only
if the sandbox already allows push ingest. The default skips event seeding,
as does the existing `--no-seed` flag.

Stop the backend and mock with Ctrl+C and discard the sandbox settings.
The registry entry persists in its disposable database.

## Troubleshoot before registering a service

| Symptom | Next check |
| --- | --- |
| Validation fails or an input is missing | Compare variable names with the template and verify certificate files exist. Avoid sharing rendered Compose configuration. |
| Backend unhealthy or frontend returns 502 | Check backend startup logs locally for database, migration, Redis, certificate or bootstrap errors. Stop on a schema mismatch. Do not reset volumes to fix an upgrade. |
| Redirect loop or a sign-in failure | Compare the browser origin, callback, issuer, cookie mode and backend reachability of discovery. Check the matching certificate and tenant. |
| Reads work but setup is missing | Verify your active role and environment with an administrator. A readonly account can investigate. It cannot register services or run active checks. |
| Browser gets HTML for a Studio API call | Verify the same-origin `/studio/` proxy and its backend upstream. The frontend route fallback can hide routing mistakes. |
