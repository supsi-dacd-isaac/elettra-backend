# ELETTRA backend

FastAPI service for ELETTRA's electric-bus planning workflow. It provides
authentication, agency and fleet data, versioned GTFS access, vehicle blocks,
consumption prediction and optimization, yearly analysis, economic assessment,
and environmental lifecycle indicators.

The backend is a separate deployment from the Vite frontend. The current
application version is defined in
[`config/elettra-config.image.yaml`](config/elettra-config.image.yaml).

## Main capabilities

- JWT authentication and user/agency administration.
- Bus-model, bus, depot/custom-location, and vehicle-block persistence.
- Versioned GTFS routes, trips, stops, calendars, variants, auxiliary trips,
  driving distance, elevation profiles, and trip statistics.
- Prediction and optimization runs for battery-only, charging, and joint
  feasibility evaluation.
- Representative-weather yearly analyses with saved configuration,
  assumptions, costs, and LCA results.
- Economic endpoints for investment, annualization, operating costs, and
  electric/diesel comparison.
- Environmental endpoints backed by the Energie Schweiz/Mobitool catalogue,
  including the parameterized annual vehicle LCA.
- Hybrid PVGIS/Open-Meteo weather reference and auditable HVAC assumptions.
- PostgreSQL persistence, MinIO object storage, readiness checks, and generated
  OpenAPI documentation.

## API layout

| Prefix | Scope |
|---|---|
| `/auth` | login, registration, current profile, password, logout |
| `/api/v1/agency` | agencies and agency users |
| `/api/v1/user` | bus models, buses, depots, and vehicle blocks |
| `/api/v1/gtfs` | datasets, routes, trips, stops, elevation, and auxiliary trips |
| `/api/v1/simulation` | prediction, optimization, statistics, weather, and HVAC provenance |
| `/api/v1/yearly-analysis` | yearly CRUD, assumptions, costs, LCA, and previews |
| `/api/v1/economic` | economic defaults and calculations |
| `/api/v1/environmental` | catalogue and environmental calculations |

Runtime discovery is available at `/docs` and `/redoc`. A lightweight public
version endpoint is exposed at `/api/v1/version`; `/health` is the public
liveness endpoint, while `/api/v1/readiness` is an authenticated administrator
check of dependencies.

See [the API reference](docs/API_REFERENCE.md) for request examples and the
complete endpoint catalogue.

## Optimization tolerance

`ELETTRA_OPTIMIZATION_MIP_REL_GAP` sets the backend's default relative MIP
optimality gap (default `1e-6`, finite values from `0` to `1`). Restart the
backend after changing it. It applies to both sizing and fixed-design charging
verification, for every optimization mode and consumption basis. Physical
feasibility tolerances are unchanged; the absolute MIP gap remains zero unless
explicitly supplied in the request.

An explicit API `mip_rel_gap` overrides this default, including `0` for an exact
gap; omitted or null values use the environment default. Each executing run
records the effective value in its existing `input_params` JSON. Invalid
environment values prevent startup. Set this variable in the container's
environment when deploying with Docker Compose.

Fleet diagnostics and tolerance benchmarks are opt-in, one-off tests. See
[`tests/README.md`](tests/README.md); do not enable them in routine release checks.

## Requirements

- Python 3.12 for the application image
- PostgreSQL
- MinIO for elevation/model artifacts in the full stack
- OSRM and external weather/LCA services for the corresponding integrations

Python dependencies are pinned through `requirements.txt` and
`requirements.lock`. The repository also contains the independently versioned
`elettra_core` feature/VECTO contract package described by `pyproject.toml`.

The Docker builder and runtime share a Python base with `pip==26.3`, replacing
the installer bundled with the upstream image. Release image checks verify this
version and run `pip check` on both native architectures. Keep this pin and the
release check aligned when updating pip; the application dependency lock does
not include this image-level build tool.

## Quick start with Docker Compose

Create the ignored local configuration from the non-secret image baseline:

```bash
cp config/elettra-config.image.yaml config/elettra-config.docker.yaml
docker compose up -d db minio minio-create-bucket
```

Before starting the API, follow the paired rollout runbook to apply any missing
migrations, create the restricted runtime login, configure keys and activate
session authentication. The default database owner is not a valid API identity.
With the required process environment/configuration prepared, start the app with
both overlays:

```bash
docker compose -f docker-compose.yml -f docker-compose.turnstile.yml \
  -f docker-compose.supervision.yml up --build app
```

The default compose mapping exposes:

- API and Swagger: <http://127.0.0.1:8002/docs>
- PostgreSQL: `127.0.0.1:5440`
- MinIO API: `127.0.0.1:9002`
- MinIO console: <http://127.0.0.1:9003>

The compose defaults are for local development only. Production must provide a
strong `APP_SECRET_KEY`, an explicit database URL, restricted CORS origins, and
least-privilege object-storage credentials. Use
`docker-compose.external.yml` for the external production deployment model.

## Run from source

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
cp config/elettra-config.image.yaml config/elettra-config.docker.yaml
export ELETTRA_CONFIG_FILE="$PWD/config/elettra-config.docker.yaml"
uvicorn main:app --host 0.0.0.0 --port 8000
```

Before starting, edit the copied configuration so `database.url` points to a
reachable PostgreSQL instance. Selected settings can also be overridden by
environment variables, including `DATABASE_URL`, `APP_SECRET_KEY`,
`APP_ALLOWED_ORIGINS`, `APP_DEBUG`, and `APP_LOG_LEVEL`.

Configuration is fail-closed: required keys must be present in the selected
YAML/JSON file. The application does not silently fill a missing deployment
configuration.

Public registration always requires a server-verified Cloudflare Turnstile
token. Login requires one after repeated incorrect credentials: by default,
three failures within ten minutes for the normalized email. Ordinary login
does not call Cloudflare. A successful login clears the failure state without
resetting request quotas. Missing configuration refuses registration and
challenged logins; it never bypasses verification.

The [Turnstile authentication guide](docs/turnstile.md) covers configuration,
local test keys, structured API errors, troubleshooting and dedicated offline
tests. The matching frontend obtains tokens for registration and conditional
login. [Shared authentication counters](docs/auth-attempt-counters.md) document
request quotas, migration 012, configuration, and disposable local SQL tests.
Apply that migration before starting the updated backend. Use official test
keys only in explicit local mode, with real outbound HTTPS to Cloudflare;
staging and production require their own matching widget credentials and exact
frontend hostnames.
The [Turnstile environment guide](docs/turnstile-rollout.md) adds the optional
Compose overlay, repeatable live local check, and later deployment sequence.
The [final local validation record](docs/turnstile-validation.md) records the
reviewed revisions, complete frontend checks, backend scope, and runtime status.

The [password recovery contract](docs/password-recovery-contract.md) defines the
implemented self-service email recovery flow, including local Mailpit delivery and
the planned `elettra@supsi.ch` sender. The
[storage foundations](docs/password-recovery-storage.md) supply migration 017,
fresh-install SQL, ORM and compatible catalogue/grant checks. The
[mail service](docs/password-recovery-mail.md) adds local Mailpit support and a
restricted persistent worker. Public request/confirmation APIs, audit and the
paired frontend are implemented. See the [verification guide](docs/password-recovery-tests.md)
and [later rollout sequence](docs/password-recovery-rollout.md).

The [email verification contract](docs/email-verification-contract.md) defines
mailbox proof before completing new public registrations, explicit compatibility
for existing accounts, and separate verification/recovery authority. The
[optional storage foundations](docs/email-verification-storage.md) add migration
018, ORM, restricted groups and read-only startup/readiness checks. The
[verification mail service](docs/email-verification-mail.md) adds separate opt-in
settings, encrypted delivery, localized messages and restricted worker/cleanup
commands. Public flows and activation remain later steps; registration is unchanged.

The [personal workspace and account documentation](docs/personal-workspaces-contract.md)
revises that target: one account can work with several companies through separate
private workspaces. It defines request/ownership boundaries, conservative legacy
data handling and the current 20-step plan. Step 4 updates documentation only;
workspace APIs and frontend are not implemented yet. The
[step 5 preflight](docs/workspace-preflight.md) adds an explicit, read-only
metadata assessment with aggregate diagnostics and optional private reports.
The [step 6 workspace storage](docs/workspace-storage.md) supplies optional
migration 019, typed resource associations, last-used preferences, restricted
groups and compatible catalogue checks. The [step 7 backfill](docs/workspace-backfill.md) adds an
operator-only journal and a resumable command to populate initial workspaces.
Schema installation alone leaves workspace data empty.

The [supervision and activity audit contract](docs/supervision-contract.md)
defines the planned global read-only supervisor, session lifecycle, event
register, retention and API boundaries for the combined CAPTCHA/supervision
release. [Global inspection APIs](docs/supervision-api.md) are now implemented;
the dashboard remains a later step.

[Migration 013](docs/supervision-schema.md) now supplies the database foundations
for that contract. This backend revision requires it and a restricted application
database login before startup; owner/superuser runtime connections are rejected.
The [work activity implementation](docs/work-audit.md) additionally requires
migration 014 for durable simulation-operation correlation and immutable guards.
The migration does not activate monitoring or change JWT/CAPTCHA behavior.

[Supervisor authorization](docs/supervisor-permissions.md) enforces an explicit
read-only route allowlist and protects supervisor accounts from agency
administration. [Session-bound authentication](docs/auth-sessions.md) now records
logins/security events and revokes sessions on logout or credential/role changes.
Configure a dedicated `AUDIT_HASH_KEY`/`AUDIT_HASH_KEY_VERSION` and perform the
documented one-way operator activation before starting this revision. Operator
provisioning is transactional and audited. The agency-independent follow-up adds
[global-supervisor creation/conversion](docs/global-supervisor-provisioning.md),
with preserved historical attribution and
[global monitoring APIs](docs/global-supervisor-monitoring.md) with the
[paired frontend](docs/global-supervisor-frontend.md) and the
[final verification gate](docs/global-supervisor-verification.md). The
[coordinated local cutover](docs/global-supervisor-cutover.md) is complete.
Work changes and simulation lifecycle
events now commit with their business state, including background/restart paths;
the dedicated inspection APIs expose saved data without computation.

## Current HVAC policy

New feasibility and yearly runs record the auxiliary-energy policy used for
reproduction:

- feasibility maps temperature to one engineering GHI value, shared by Mean
  and Q95 evaluation;
- yearly analysis uses hourly PVGIS GHI interpolated at every service minute,
  with the saved temperature clusters, GTFS timezone, daylight saving, and
  PVGIS offset;
- terminal HVAC covers at most the final 10 minutes at the same stop, uses an
  empty bus, excludes depots, and does not model thermal inertia;
- fixed auxiliaries are applied during trips, not during terminal waiting.

The authenticated auxiliary-assumptions endpoints expose the policy summary
and, on request, the complete reproduction inputs. Historical runs retain their
recorded legacy behavior. See
[HVAC operational policy](docs/hvac-operational-policy.md) and
[VECTO HVAC templates](docs/VECTO_HVAC_TEMPLATES.md).

## Bus models and LCA size resolution

New bus models store both the user-selected LCA category in `specs.size` and
the physical length in `specs.bus_length_m`. Environmental calculations use
the explicit `size` when present. For legacy rows only, a validated physical
length is converted to the catalogue category as follows:

- `<= 10 m` → `9m`
- `> 10 m` and `<= 14 m` → `13m`
- `> 14 m` → `18m`

Missing, boolean, non-finite, non-numeric, or non-positive lengths are rejected
instead of guessed. The same resolver is used by vehicle-block and yearly LCA
endpoints. No category is inferred from the model name.

## Database initialization

The local PostgreSQL container initializes an empty volume from
`db/elettra_schema_init.sql`. Existing deployments must apply the required
migrations/schema updates explicitly; mounting the initialization script does
not migrate a populated volume.

See:

- [Automatic database initialization](docs/DB_AUTO_INIT.md)
- [Database schema updates](docs/database-schema-updates.md)
- [GTFS datasets](docs/gtfs-datasets.md)

## Supervision operations

The accepted [agency-independent supervisor contract](docs/global-supervisor-contract.md)
defines the implemented update and its entire-database compatibility requirements.
Contract, [storage preparation](docs/global-supervisor-schema.md) and
[global authentication/audit](docs/global-supervisor-auth.md) and
[operator provisioning/conversion](docs/global-supervisor-provisioning.md) and
[global monitoring](docs/global-supervisor-monitoring.md) and the
[paired frontend](docs/global-supervisor-frontend.md) and
[final verification](docs/global-supervisor-verification.md) are implemented;
the [local cutover](docs/global-supervisor-cutover.md) is complete on schema 016
with the final global-supervisor constraint. Staging, production and the combined
release remain separate, later operations.

[Retention maintenance](docs/supervision-maintenance.md) uses a separate database
identity and bounded, preview-first cleanup. The
[paired CAPTCHA/supervision rollout](docs/captcha-supervision-rollout.md) documents
cutover, scheduling, supervisor provisioning and audited restore/rollback.

## Tests

The combined CAPTCHA/supervision verification workflow is documented in
[`docs/combined-release-checks.md`](docs/combined-release-checks.md). It includes
a disposable full-stack runner and the complete frontend regression gate.

The full release gate is the pytest suite:

```bash
./run_tests.sh
```

The wrapper activates `.venv` when available, sets the test environment,
validates that local database/backend targets are the dedicated staging stack,
and forwards additional pytest arguments. For example:

```bash
./run_tests.sh tests/test_lca_size.py -q
./run_tests.sh -k yearly -q
```

Tests that require deployment GTFS data, OSRM, MinIO, or private model artifacts
remain explicit opt-in integration tests. Do not interpret those skips as unit
coverage of the external service.

## Documentation

- [API reference](docs/API_REFERENCE.md)
- [Aggregate feasibility contract](docs/aggregate-feasibility.md)
- [Grid energy and annual LCA](docs/GRID_BUS_ENERGY_AND_LCA.md)
- [Diesel-heating emissions](docs/DIESEL_HEATING_EMISSIONS.md)
- [Hybrid TMY weather](docs/hybrid-tmy-pvgis-openmeteo.md)
- [HVAC operational policy](docs/hvac-operational-policy.md)
- [Feature extraction contract](docs/FEATURE_EXTRACTION_CONTRACT.md)
- [Threat response guide](docs/THREAT_RESPONSE_GUIDE.md)

## Release

`.github/workflows/container-release.yml` checks that the semantic tag matches
the application version in `config/elettra-config.image.yaml`, initializes a
clean PostgreSQL database, runs pytest, builds native AMD64/ARM64 images, and
publishes the release only after verification succeeds.

Backend `1.6.0` promotes `1.6.0-rc.2` without functional changes and pairs with
frontend `0.11.0`. See [release notes](CHANGELOG.md). Existing installations
require migration `010_hvac_weather_snapshots.sql` if not already applied;
back up the database first. Saved historical analyses are not rewritten.
