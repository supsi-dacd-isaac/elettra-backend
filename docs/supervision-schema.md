# Supervision database foundations (migration 013)

Follow-up step 2 adds [migration 016 storage preparation](global-supervisor-schema.md)
for the [agency-independent supervisor contract](global-supervisor-contract.md).
The expansion changes no existing data and temporarily preserves affiliated
supervisors; conversion/final enforcement are later operations. Whole-database
restored-copy checks precede any deployment. Migration 016 is required by the
updated checkout's ORM/preflight but has not been applied to the local deployment.

Migration [013_supervision_schema.sql](../db/migrations/013_supervision_schema.sql)
implements the storage part of the [supervision contract](supervision-contract.md).
It does not assign supervisors, activate monitoring, issue session-bound JWTs,
record user activity, change CAPTCHA rules or expose supervision endpoints.
Those behaviors belong to the later implementation steps.

The current implementation also requires migration 014; see
[work activity](work-audit.md) for its indexed immutable operation links and the
producers implemented in step 5. Migration 013 itself remains unchanged.

## Stored structures

| Structure | Purpose |
| --- | --- |
| `users_role_check` | Adds the database value `supervisor`; public account-management schemas still accept only ordinary roles |
| `supervision_state` | Singleton schema version, immutable installation time and initially null activation time |
| `auth_sessions` | Login-time user/agency snapshots, absolute expiry, last seen and one-way revocation |
| `audit_events` | Typed events, identity/agency snapshots, request/job correlation, bounded JSON metadata and unique deduplication key |
| Run/analysis agency columns | Nullable immutable `agency_id_at_creation` / `agency_name_at_creation` on prediction runs, optimization runs and annual analyses |
| Run `started_at` | Nullable actual execution-start time on prediction/optimization runs, to support later duration reporting |

Events and sessions deliberately have no foreign keys to live users, agencies,
resources or each other. Deleting a resource/account or cleaning up a session
cannot cascade into the audit register. Session authentication will still require
the live account in step 4; lack of an FK is not permission to authenticate a
deleted account. The snapshot owner/user UUIDs are historical identities.

Existing rows retain null agency context and start times. There is no snapshot,
login, event or activation backfill, and no change of an existing user's role.
Snapshot pairs must be complete and nonblank when present. An update trigger
rejects changes to recorded context and also prevents presenting a newly filled
legacy snapshot as historical fact. Future writers must supply a new work's
snapshot at INSERT, using the server's verified agency context.

Audit metadata must be an object with a PostgreSQL text representation of at
most 8192 bytes. The ORM attribute is `AuditEvents.event_metadata`, mapped to SQL
column `metadata` because SQLAlchemy reserves the Python attribute `metadata`.
The database validates the version/action/category/actor vocabulary, hash shapes
and deduplication identity. Per-action metadata allowlisting and redaction belong
to the event writer in later steps; SQL constraints alone do not redact secrets.

Indexes support chronological pagination and user, owner, agency, resource,
session and operation filters. Separate category/time and ended-session indexes
support bounded retention cleanup without scanning/deleting business records.

## Installation identity and runtime grants

Migration execution needs ownership of the affected business tables and
`CREATEROLE` when the following groups do not already exist. An operator can
pre-create these unprivileged NOLOGIN groups instead. The migration refuses
existing groups with privileged role attributes; it never logs in as, promotes,
or adds an application login to either group.

| Group | Granted capabilities on the new structures |
| --- | --- |
| `elettra_audit_writer` | SELECT/INSERT events and sessions; UPDATE only session `last_seen_at`, `ended_at`, `end_reason`; SELECT state |
| `elettra_audit_maintainer` | SELECT/DELETE events and sessions; SELECT state and UPDATE only `activated_at` |

The deployment must use a separate, unprivileged application LOGIN with writer
membership and the existing business-table permissions it needs. It must not be
the database/schema/table owner, a superuser, a role creator, or a maintenance
member. Credentials and membership changes are deployment operations, not part
of this commit. Do not grant all privileges on all public tables to this login:
that would restore the audit DELETE/UPDATE rights that this design removes.

Startup and authenticated readiness inspect actual effective table/column
privileges, role memberships and both `current_user` and `session_user`.
Authenticating as a superuser and then using `SET ROLE` is not an acceptable
replacement for restricted credentials. The preflight requires the new columns,
types/defaults/nullability, validated checks, PK/unique keys, usable indexes,
enabled guard triggers, singleton state and restricted writer privileges.
Missing/partial migration or unsafe privileges fail startup and produce unhealthy
readiness with the migration path. Startup never executes DDL, grants or repair.
Public `/health` remains liveness-only.

Update triggers protect audit rows from UPDATE, session identity/expiry from
changes, last-seen time from moving backwards, and revocation from reversal.
Installation time cannot change and activation may be set once but never reset.
These are application integrity guarantees; database owners can still change
DDL. Maintenance cleanup must use its own credentials and enforce configured
retention and ended/expired-session predicates. This step supplies the storage,
privileges and indexes; it does not implement or schedule cleanup or activation.

## Later deployment procedure

Before a deployment of this backend revision, back up the database and apply
migration 012 if it has not already been installed. Run migration 013 using the
reviewed migration identity, for example:

```bash
psql "$ELETTRA_MIGRATION_DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f db/migrations/013_supervision_schema.sql
```

The migration encloses its changes in a transaction and can be reapplied without
replacing users, sessions, events or activation history. Do not wrap it in a
second transaction. Creation of indexes and validation of the role/context
constraints take table locks; schedule migration with the later coordinated
release and investigate lock errors before retrying. Configure/review the
runtime LOGIN's effective grants before starting the updated application.
An existing deployment using owner/superuser credentials will intentionally fail
the new preflight until that deployment is configured with restricted credentials.
No existing deployment database has been migrated by these tests.

New installations use the checked-in [initialization schema](../db/elettra_schema_init.sql).
The [source schema](../db/elettra_schema.sql) embeds the canonical SQL for both
012 and 013 so [schema preparation](../scripts/prepare_init_schema.sh) preserves
them. Regenerating the init file must not discard authentication counters.
An older application revision does not enforce the new supervisor/session
contract; no supervisor may be provisioned before the later authorization step
is implemented and deployed. This commit does not change current JWT semantics.

## Isolated checks

With the backend `.venv`, Docker and cached `postgres:18-alpine` image:

```bash
bash scripts/test_supervision_schema.sh
# Repeat against the cached CI major version:
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh
```

The runner creates a disposable PostgreSQL container with a random loopback port,
a temporary filesystem, and at most eight allowed CPUs for both PostgreSQL and
Python. It never reads deployment `.env` files or restarts application containers;
its container is removed on exit. The fixed tests use `--noconftest` because they
provide their own explicit disposable target guard or fake all runtime services.
This is not a way to bypass the general API suite's deployment-target checks.

SQL tests accept only `SUPERVISION_TEST_DATABASE_URL` with a loopback host and
the exact database name `elettra_supervision_tests`, without query/fragment
overrides; they also verify `current_database()` before destructive setup. Each
case recreates only that database's public schema. The fixture uses migration
credentials for DDL and a genuinely separate LOGIN for runtime checks, rather
than merely assuming a role on a superuser connection. Missing SQL configuration
skips locally and fails in CI. The release workflow provisions this separate
database alongside the existing API and CAPTCHA test databases (PostgreSQL 16).

Coverage includes fresh-init/migration parity, repeatability without backfill,
model mapping, history after cascading account/resource deletion, deduplication,
metadata/identity checks, immutable work context, session revocation, activation,
effective/inherited privilege escalation, and missing/weakened schema. Offline
tests verify startup/readiness failure and public liveness without contacting
MinIO, a CAPTCHA provider, or an application database.

Local validation on 2026-11-27: 63 dedicated tests passed on PostgreSQL 16 and
the same 63 passed on PostgreSQL 18; the existing isolated authentication/CAPTCHA
runner passed 239 tests. Shell/Python/workflow checks, document links and schema
regeneration reproducibility also passed. These are step-2 checks, not a complete
application/browser/build release gate. No application, staging or production
database was migrated.

The later [retention maintenance command](supervision-maintenance.md) now supplies
bounded physical cleanup. The migration itself does not install a scheduler.
See the [paired rollout/restore runbook](captcha-supervision-rollout.md) for
activation, separated credentials and auditable restored-session revocation.

Migration `015_supervision_history_floors.sql` adds nullable `activity_history_from`,
`security_history_from` and `sessions_history_from` to the singleton state. They
are monotonic completeness boundaries, distinct from original installation and
activation. Maintenance receives UPDATE on those three columns only; the writer
retains SELECT-only state access. Deletes and floor advancement are atomic. A
longer retention cannot reset a floor or recreate deleted history; restore
preparation advances floors to cover gaps after a backup. Init, ORM and storage
preflight require migration 015 and share the updated monotonic trigger.
