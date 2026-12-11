# Combined CAPTCHA and supervision checks

Point 10 adds a repeatable integration environment for the combined release.
It does not deploy, publish images, migrate an existing database, activate real
accounts or provision a real supervisor. Point 11 now supplies release preparation and physical
[retention cleanup](supervision-maintenance.md), including migration 015 coverage
floors. Publication/deployment remain separate operations.

## Run the isolated checks

Use Linux, Docker, Python 3.12, a virtualenv synchronized with
`requirements.lock` plus pytest/pytest-asyncio, and the sibling frontend checkout
with npm dependencies and Playwright Chromium installed. The runner rejects
pinned dependency drift before creating containers. Images must already be
cached; it never pulls them implicitly.

```bash
.venv/bin/python scripts/test_combined_release.py \
  --backend-image ghcr.io/supsi-dacd-isaac/elettra-backend \
  --frontend-image nginx:alpine
```

The backend image supplies the Python 3.12/Linux runtime; **application source
and installed Python packages come from the current checkout/active virtualenv**,
not the older application embedded in that image. A cached Elettra frontend
image can replace `nginx:alpine`: its old assets and configuration are replaced
with the current build and nginx template. The runtime script receives the same
executable mode as `COPY --chmod=755` in the production Dockerfile.

Use `--suite backend` for the complete backend suite, `--suite live` for the
integrated browser cases, or the default `--suite all` for both. `--frontend`
selects the sibling frontend location. `--output` selects a **new** evidence
directory; existing directories are rejected. The runner limits its process,
children and containers to the first eight allowed logical CPUs. Live browser
cases run serially on desktop Chromium and Pixel 5.

The default backend suite keeps the CI database guard unchanged: its loopback
port 5432 belongs to a new PostgreSQL 18 network namespace, not the host. It
initializes separate databases for the full suite, destructive schema/session
regressions and the live application. Live application startup runs the real
lifespan checks against PostgreSQL and a separate temporary MinIO bucket. The
API uses a restricted SQL role with append-only audit grants. Runtime session
authentication is activated and the fixture supervisor is assigned using the
operator services, within that disposable database only.

The runner snapshots Git-tracked working files and excludes deployment dotenv
files. Live credentials, JWT/audit keys and seven users/two agencies are synthetic.
Containers share only their own network namespace; published ports are random
and bound to `127.0.0.1`. PostgreSQL and MinIO data live in tmpfs. On completion,
failure or interrupt, cleanup checks each container's run label before removal.
Python runs as the invoking UID/GID so generated files remain removable. The
temporary source, bundle and credential manifest are removed; evidence remains
under `/tmp/elettra-integration-results-*` unless an output path was supplied.

The frontend refuses implicit targets, known deployment/test-server ports,
non-loopback URLs, mismatched run IDs, unexpected container names and identities
outside the synthetic email domain. Before writing, it verifies both the Docker
ownership label and the test-only HTTP identity endpoint. That endpoint and the
fixture loader exist only in `test_support`; production `main:app` never imports
them. Importing the fixture requires a matching local marker and its exact test
DSN. No test-only HTTP write endpoint is added.

## What crosses the actual stack

For enabled registration use `bash scripts/test_verification_stack.sh`. It
exercises the paired compiled frontend, restricted API, PostgreSQL, verification
worker and Mailpit through account completion and selection of a second workspace.
[Verification deployment and tests](workspace-verification-rollout.md)

The 20 desktop/mobile cases cover the following paths.

- Closed registration when email verification is disabled, three durable failed logins,
  challenged login through the UI, and reset of the failure window after success.
- A supervisor login through the compiled UI, real user/session/agency lists,
  agency filters, and saved predictions, optimizations, annual analyses, all six
  resource types, user details and event details.
- Redaction of nested private canaries, `private, no-store`, a single audit event
  per successful detail read, and no additional detail audit on language/tree
  changes. A fingerprint of business tables stays unchanged during inspection.
- Server-side refusal for analyst/viewer/admin accounts, forged stored UI roles,
  supervisor CRUD/calculation attempts, and cross-owner resource reads.
- Real owner CRUD and committed events with actor, owner, agency and session
  attribution; audit failure returning 503 without a private detail, followed by
  successful UI Retry after restoring the disposable writer grant.
- Missing/deleted saved resources without business API/calculation fallback,
  logout/token replay, and password changes revoking two device sessions.

Business/auth/session/supervision HTTP endpoints are never mocked. Only external
boundaries are deterministic: Cloudflare's script/provider response and the
breached-password lookup. The real CAPTCHA verifier and durable PostgreSQL
limiter still execute; fixture login request budgets are raised to support rapid
shared-IP cases, while the three-failure threshold stays unchanged. Default
budgets and provider error contracts remain covered by the complete backend
suite. This integration run does not prove Cloudflare reachability or production
keys/hostnames. It uses the explicit legacy elevation namespace, does not load
private scientific artifacts and does not submit scientific solver jobs. Saved
work is fixture data; submission/worker audit transitions are covered by the
backend regression suite. Configured deployment/provider/scientific smoke checks
remain required for the later release.

## Complete frontend regression gate

Run the full frontend gate **after** the disposable Docker run has finished.
Starting/stopping Docker networks while Chromium is loading Vite modules can
cause `ERR_NETWORK_CHANGED`. Machine suspend can also cause
`ERR_NETWORK_IO_SUSPENDED` and interrupted requests. Preserve the failure
evidence and verify affected cases before accepting the gate; do not hide
failures with automatic retries. Keep the source browser server unchanged and
the machine awake while tests run. Use the default four browser workers within
the eight-CPU budget to preserve the existing long-scenario deadlines.

```bash
cd ../frontend
task_cpus="$(python3 -c 'import os; print(",".join(map(str, sorted(os.sched_getaffinity(0))[:8])))')"
taskset --cpu-list "$task_cpus" npm test
taskset --cpu-list "$task_cpus" npm run test:e2e -- --workers=4
taskset --cpu-list "$task_cpus" npm run build:local
taskset --cpu-list "$task_cpus" npm run test:dist -- --workers=4
```

`build:local` forces same-origin API calls and prevents ignored production dotenv
values from targeting a deployment. Bundle tests must not weaken origin checks.
The deterministic global `/api/v1/version` mock remains enabled for source E2E
runs without a backend. Investigate every unexpected proxy/unmocked API failure.
Live tests use their own config/directory and real version endpoint, so ordinary
source, unit and bundle suites never attempt to discover a live deployment.

Evidence includes full pytest output, browser output, dependency versions,
immutable runtime image IDs and source commit IDs, build output and owned
container logs. These are checkout checks, not an immutable release-image gate;
image build/publication, production settings and deployment checks follow later.

## Verification recorded on 2026-11-29

The complete backend suite passed on disposable PostgreSQL 18: **1870 passed,
74 skipped, five deprecation warnings**. Skips explicitly require optional
GTFS/provider/model/VECTO configuration absent from this environment. The new
runner/context safety regressions passed separately: **17 passed**, also inside
the UID/GID-matched runtime container. The real compiled-frontend/API/PostgreSQL
suite passed all **18 desktop/mobile cases**, with normal application startup,
restricted runtime credentials and successful cleanup of owned containers and
temporary files. The active runtime dependency versions matched the lock.

The application sources were backend `8e2ae40` and frontend `ad05b6b`; point 10
adds test infrastructure and documentation without changing application code.
The cached runtime image IDs, version inventory and logs are recorded by the
runner. These results do not replace the later immutable release-image,
configured external-provider or deployment verification.

Point 11 subsequently adds runtime maintenance and migration 015. Its final
backend, PostgreSQL 16/18, live integration and packaging evidence is recorded
in [maintenance verification](supervision-maintenance.md#results-recorded-on-2026-11-29).
The point-10 counts above describe that earlier test-infrastructure commit.
