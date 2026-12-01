# Password recovery storage (step 2)

Implements the SQL/ORM foundations of the
[recovery contract](password-recovery-contract.md) on `codex/password-recovery`.
The APIs, mail worker and frontend forms are implemented in the later commits.
Normal application startup still defaults to recovery disabled; applying SQL
and enabling a deployment are separate operations described in the rollout guide.

## SQL integration artifacts

| File | Purpose |
| --- | --- |
| [`017_password_recovery.sql`](../db/migrations/017_password_recovery.sql) | Incremental, transactional upgrade of a database already migrated through 016. |
| [`elettra_schema.sql`](../db/elettra_schema.sql) | Complete canonical schema, including the exact migration-017 block. |
| [`elettra_schema_init.sql`](../db/elettra_schema_init.sql) | Generated initialization script for an empty database, including migration 017 and the existing auxiliary-calendar seeds. |
| [`prepare_init_schema.sh`](../scripts/prepare_init_schema.sh) | Regenerates the init script from the canonical schema; regeneration is covered by a regression test. |

Existing databases use the incremental migration, not the complete schema or
initialization script. Bootstrap files are for new, empty databases. Do not
restore/reseed the application database to install this feature.

Migration 017 runs as the migration owner with role-management capability in
one transaction, with a five-second lock timeout and thirty-second statement
timeout. It adds two empty tables, their checks/indexes/guards, three restricted
NOLOGIN groups and an expanded audit action/category vocabulary. It never
inserts, updates, deletes, truncates or backfills existing user, session, event,
simulation, fleet, GTFS, result or provenance rows. It does not change session
authentication activation, audit retention floors or the global-supervisor
agency rules.

Reapplication preserves existing recovery rows as well. A one-table partial
installation is rejected and rolled back, rather than guessed or recreated.
Full catalogue validation rejects other incomplete/drifted definitions; rerunning
`CREATE ... IF NOT EXISTS` is not a substitute for operator review of drift.
No migrations or grants run automatically during startup/readiness.

## Tables and integrity

`PasswordRecoveryJobs` maps `public.password_recovery_jobs`:

- A user snapshot may be null only for `reset_link`, permitting the same request
  path for unknown addresses. `password_changed_notice` has a user snapshot.
- Purpose is `reset_link` or `password_changed_notice`; state is `queued`,
  `processing`, `retry`, `sent`, `discarded`, `failed` or `expired`.
- Non-terminal payloads have exactly 4112 ciphertext bytes (4096 padded payload
  bytes plus the authenticated-encryption tag), a 12-byte nonce and a bounded
  key-version identifier. The delivery/encryption implementation is step 3;
  these columns are opaque storage, not proof of successful encryption.
- Terminal rows clear ciphertext, nonce and encryption key version atomically
  and record completion time. Identity/lifetime, finalized rows and prepared
  payloads cannot be rewritten through UPDATE, even by the table owner.
- Worker claims have a new lease UUID, a lifetime of at most 60 seconds and an
  incremented attempt count, capped at three. Live leases cannot be stolen or
  extended in place. The worker must additionally use the captured lease UUID
  in its update predicates; a trigger cannot infer which claim a client holds.
- Preparation occurs under a live lease. A retry retains the prepared payload
  and deadline; terminal cleanup erases it. Ready, expired, leased and per-user
  scans have dedicated indexes.

`PasswordResetTokens` maps `public.password_reset_tokens`:

- The token digest and credential binding are 32-byte values; the binding key
  version has a constrained identifier. No token secret, email or duplicate
  password hash is stored in this table.
- A unique digest supports lookup; a unique job ID prevents a second token
  being minted for the same job. The job must be a `reset_link` for the same
  user and exactly the same acceptance/expiry timestamps, enforced by a
  composite foreign key, not an application-only convention.
- Expiry is exactly 15 minutes after the original acceptance. Finite timestamps
  are required. Consumption and invalidation are mutually exclusive, one-way
  finalizations; consumed links cannot be reopened, retargeted or extended.
- A live token cannot be deleted directly. Expired or finalized recovery rows
  can be removed by maintenance. Unexpired jobs cannot be deleted merely
  because their email was sent: a still-valid token must remain usable.

Foreign keys cascade only from a user/job into the new recovery rows. Deleting
a user can remove its recovery secrets, but never deletes or changes the
existing independent audit/session/provenance history. No reverse cascade to
the user or business data is introduced.

Both kinds of mail job currently have a 15-minute delivery deadline; this does
not promise inbox arrival. The contract's cleanup maximum remains 24 hours
after rows become unusable. Scheduling, transport retries and cleanup execution
are later service/tooling work; defining indexes and grants does not start them.

## Restricted service groups

Migration 017 creates the following NOLOGIN groups and rejects unsafe existing
definitions or inherited memberships on those groups:

| Group | New-table access | Existing-user access |
| --- | --- | --- |
| `elettra_recovery_api` | Read token digests/bindings; finalize tokens. Insert jobs and read metadata; cancel jobs and clear protected payloads. Cannot read queued ciphertext, mint tokens, delete/truncate recovery data or change token identity. | Read only identity/credential-binding columns; update only `password_hash`. Existing authenticated API business/audit grants remain separate. |
| `elettra_recovery_worker` | Read/prepare leased jobs; insert token identity/digest/binding fields and invalidate tokens. Cannot consume tokens or insert finalized token fields, enqueue arbitrary jobs, delete/truncate rows or reset a password. | Read `id`, `email`, `password_hash`, `role`, `company_id` for binding checks only. |
| `elettra_recovery_maintainer` | Read cleanup metadata and delete unusable recovery rows. Cannot read token digests/bindings or mail ciphertext, update lifecycle state or alter storage. | Read IDs only, for deletion guards. |

PUBLIC and the existing audit writer/maintainer groups receive no new recovery
rights. Assign the new groups to dedicated service logins explicitly during a
later reviewed deployment; the migration does not choose or alter deployment
login memberships. A worker/cleanup login must not inherit the API's business
or audit mutation rights. Runtime principals cannot own tables, schema, database
or guard functions, inherit elevated capabilities, control replication behavior,
or create objects in `public`.

Column-level grants are intentional. For example, the API can enqueue a job
with `RETURNING id`, but cannot use `RETURNING *` or a full ORM SELECT that
includes the encrypted payload. The worker has no password-update permission,
and maintenance has no access to mail contents. Encrypted payloads remain bound
to external keys; SQL contains no credentials or recovery encryption keys.

## Backward compatibility and catalogue checks

`validate_supervision_schema(session, password_recovery_enabled=False)` remains
the normal startup/readiness entry point. Its one SQL snapshot also reads the
new catalogue metadata without selecting any job/token data:

- **Disabled, schema 016:** accepts the exact legacy audit vocabulary and no
  recovery tables. Existing login/monitoring need neither migration 017 nor
  recovery-role membership, SMTP credentials or a mail worker.
- **Disabled, schema 017:** requires both complete tables, expanded audit
  vocabulary, types/defaults, validated/enforced checks, keys/indexes, safe
  guards and precise group grants. No service-login membership is assigned by
  validation. Partial or malformed storage fails even when disabled.
- **Enabled:** additionally requires the complete 017 shape and the API
  caller's exact effective recovery rights. Other inherited grants cannot
  silently broaden recovery permissions.

`validate_password_recovery_storage(..., principal='worker'|'maintainer')`
provides the corresponding service preflight. It rejects extra access to
existing public business/history tables, as well as missing recovery rights.
Storage-only operator validation can inspect the catalogue without pretending
that an owner login is a valid runtime service identity.

Check expressions preserve literal case and boolean parentheses during
comparison. PostgreSQL 18's additional native NOT NULL catalogue entries are
validated against column nullability rather than treated as extra application
checks. PostgreSQL 16's catalogue has no such entries. Enforcement flags are
read compatibly across both versions; unvalidated/non-enforced checks do not
constitute ready storage. See the official
[PostgreSQL 18 catalogue](https://www.postgresql.org/docs/18/catalog-pg-constraint.html)
and [PostgreSQL 16 catalogue](https://www.postgresql.org/docs/16/catalog-pg-constraint.html).

An old binary that expects only the pre-017 audit catalogue may reject its
expansion. The later deployment should first install a compatible binary with
recovery disabled, then apply the migration and explicit grants before enabling
the complete feature. Never reset authentication activation or history to make
an incompatible binary accept a migrated database.

Migration 017 is explicitly included in the Docker build allowlist and in the
native release-image artifact check. The new SQL tests are collected by the
existing complete CI suite; the local runner exposes the dedicated
`--password-recovery` mode. This step does not build/publish a release image or
run a release workflow.

## Dedicated verification

The runner creates and removes its own PostgreSQL container, with bounded
tmpfs data, an ephemeral loopback port and no application volume. Test fixtures
reject deployment or ambiguous DSNs. Both commands are safe disposable tests:

```bash
taskset --cpu-list 0-7 bash scripts/test_supervision_schema.sh --password-recovery
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  taskset --cpu-list 0-7 bash scripts/test_supervision_schema.sh --password-recovery
```

The dedicated tests cover disabled 016/017, enabled API/service grants, fresh
bootstrap versus incremental-schema parity, repeatability, raw SQL tampering,
digest/nonce/payload/lifetime constraints, per-user/job ownership, single token
per job, concurrent consumption, immutable prepared/finalized data, payload
erasure, live-row cleanup protection, expired cleanup, user-delete cascades,
audit-category expansion and sanitized probe failures.

Preservation tests fingerprint every pre-existing typed row, relation, sequence,
foreign key and large object, including custom schemas/tables, duplicate keyless
rows and saved simulation/analysis JSON. The only permitted additions are the
two empty recovery tables and their explicitly verified outgoing foreign keys.
Both affiliated users and a null-agency supervisor are exercised. No application
database, actual password, mailbox, existing user session or running simulation
is changed by these tests.

Local verification on 2026-12-01:

| Check | Result |
| --- | --- |
| Schema/runtime/global-supervisor/recovery suite, PostgreSQL 18 | 139 passed |
| Same suite, PostgreSQL 16 | 139 passed |
| Additional populated-queue/token migration-reapplication regression | 1 passed on each version; the other 139 cases were deselected for these additional runs |
| Existing schema/API/privacy/authorization regressions, PostgreSQL 18 | 385 passed |
| Docker build-context regressions | 6 passed |
| Actual Docker allowlist, isolated scratch artifact | Packaged migration 017 matches the tested SQL byte for byte |

The application implementation was unchanged between the suite and the
additional reapplication check. The dedicated mode now collects all 140 cases.
The SQL suites report only the existing passlib `crypt` deprecation warning.
No migration or service-role assignment was applied to the existing local
deployment; no actual email, application rollout, push, tag or release occurred.

The unreleased migration 017 includes the credential-generation column and
invoker trigger described in the contract. It uses a constant default, preserves
every original users column/value, and grants only generation SELECT to recovery
API/worker groups. Existing User ORM projections remain unchanged, retaining
pre-017 disabled-mode compatibility. Incremental/full/init SQL stay identical.
