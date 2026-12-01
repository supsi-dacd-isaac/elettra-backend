# Global-supervisor storage (follow-up step 2)

This implements the schema preparation in the
[agency-independent supervisor contract](global-supervisor-contract.md).
Migration `016_global_supervisor_storage.sql` is an expansion: it changes no
existing row, affiliation, role, session status, saved result or historical event.
No deployment database is migrated by repository tests.
[Global authentication/audit](global-supervisor-auth.md) is now implemented in
step 3 and [operator conversion](global-supervisor-provisioning.md) in step 4;
[monitoring](global-supervisor-monitoring.md) and the
[frontend](global-supervisor-frontend.md) are implemented in steps 5–6.
The [final verification](global-supervisor-verification.md) and
[coordinated local cutover](global-supervisor-cutover.md) record the later gates
and operational state.

## Prepare, convert, enforce

Preparation and conversion are separate so the schema can be rehearsed without
invalidating an existing affiliated supervisor or its saved-work attribution.

| Phase | Ordinary accounts | Supervisor accounts | Execution |
| --- | --- | --- | --- |
| Existing schema 015 | Valid agency required | Valid agency required | Deployment before the follow-up cutover |
| Expansion 016 | Valid agency required | Null or existing valid affiliation | Isolated migration/copy checks in step 2 |
| Coordinated conversion | Valid agency required | Operator captures legacy provenance, clears affiliation and revokes affected sessions atomically | Audited operator workflow in the coordinated step-8 procedure |
| Final constraint | Valid agency required | Null affiliation required | Explicit owner-only cutover after conversion |

The final target remains a global supervisor with no affiliation. Expansion does
not grant a new permission or make the existing backend support null agencies.
The final constraint is deliberately not part of automatic schema initialization
or migration 016; applying it while legacy supervisors remain affiliated fails.
The paired runtime and operator changes must be ready before converting users.

Migration 016 drops only the column NOT NULL attributes that need to support the
new context. `users_agency_check` still rejects ordinary accounts with null agency,
and the original GTFS foreign key and its existing behavior are preserved.
Already-affiliated supervisors remain readable without conversion. No default
agency, placeholder account or guessed affiliation is introduced.

## Session snapshots

`auth_sessions.role_at_login` is a nullable, immutable text snapshot. Existing
rows retain null for that new field; the current role is never backfilled as a
past role. Existing agency snapshots and all other values stay unchanged.

The validated context/role checks accept:

- Legacy rows with unknown login role and a complete, nonblank agency snapshot.
- New ordinary-role rows with a complete, nonblank agency snapshot.
- New `supervisor` rows with both agency snapshot fields null.

Unknown roles, half-present agency pairs, blank agency labels and agency-free
ordinary/unknown-role contexts are rejected. Existing expiry/presence/revocation
guards remain intact. Even the owner cannot backfill/change a role snapshot
through UPDATE. Application writers retain UPDATE on last-seen/end fields only;
new columns grant no additional write privilege. The old writer can continue to
insert its existing agency-bearing rows without a new role snapshot during the
preparatory phase. Step 3 supplies the explicit snapshot for new ordinary/global
sessions and retains the legacy format for still-affiliated supervisors.

## Legacy attribution provenance

`supervision_agency_provenance` is a new, initially empty structure. It records a
resource kind/UUID, owner UUID, agency ID/name, operation UUID, capture time and
fixed basis `owner_affiliation_before_global_scope`. Its composite resource key
prevents duplicate or overwritten attribution. Owner and operation indexes
support the later transition and inspection workflows.

This is evidence captured at an explicit operator transition, not a creation-time
snapshot. No migration or read populates it. The later workflow must capture only
verified, consistent derivations, preserving their meaning without writing into
immutable `agency_id_at_creation` fields or guessing missing historical context.
[API integration/provenance labeling](global-supervisor-monitoring.md) is implemented
in step 5; an empty table alone does not satisfy the contract's legacy-attribution
acceptance gate.

There are no foreign keys to live users/agencies/resources: deletion or audit
retention cannot erase the evidence needed to understand surviving saved work.
The migration owner may INSERT; runtime and maintenance groups have SELECT only.
An immutable trigger rejects UPDATE and DELETE, even after a mistaken grant.
The maintenance command cannot prune this table. No business resource, JSON,
owner, result, state/coverage timestamp or existing audit row is modified.

## Schema checks and distribution

ORM, canonical dump and regenerated initialization schema include the expansion.
Startup/readiness preflight requires migration 016, validated checks, nullable
columns, the original user-agency foreign key, immutable triggers and provenance
indexes. It rejects runtime provenance INSERT/UPDATE/DELETE, including inherited
column grants. The optional final constraint is validated if present; expansion
and finalized schemas share the same read model and storage version.

The schema and smoke fixtures exclude provenance from business CRUD grants.
The Docker runtime allow-list includes migration 016 and the final enforcement
SQL; native image gates verify their presence. Existing credentials, separate
runtime/maintenance identities, audit settings and retention policy are unchanged.
Do not restart/redeploy an older database against this checkout's new preflight
before the later coordinated migration/application cutover. Conversely, the
pre-016 validator expects the old column nullability and guard definitions: an
unmodified old backend is not a compatible rollback/startup target for schema
016, even while supervisor rows still retain their old affiliation.

## Complete data-preservation proof

With locked local dependencies and cached PostgreSQL matching the backup's major
version, run the restore-only proof against an explicit protected custom backup:

```bash
python scripts/test_global_supervisor_copy.py \
  --backup /protected/backup/local-source.dump \
  --output /protected/evidence/new-directory
```

There is no deployment DSN argument or application `.env` lookup. The runner
creates a uniquely labelled disposable container/volume, binds PostgreSQL to a
random loopback-only port, checks its identity and database name, and restores
with no owner/ACL reuse. Isolated audit groups are recreated. No source database
connection is made by this runner; obtaining the consistent backup is a separate
read-only operation. Private rows stay inside the isolated volume, which is
removed with the owned container after the proof.

Before and after applying the migration, it reads every typed value from every
non-system table, including unmodeled schemas and materialized views. Full COPY
BINARY streams are ordered by primary key or complete row for keyless tables and
hashed with SHA-256 without retaining payloads in logs. Duplicate rows and nulls
are preserved. Old columns are projected explicitly so an added nullable column
cannot hide a change. The new role column is separately checked to remain null
for all old sessions, and the new provenance table must remain empty.

The proof compares complete streams, row counts, original column types, foreign
keys, sequence definitions/state, large-object metadata and every large-object
page. It repeats the migration and the comparison for idempotency. Every changed,
missing or unexplained additional table/value blocks success. Foreign tables
require an explicit offline-copy procedure and are refused rather than queried
against an external system. Restore evidence contains hashes/metadata, not saved
simulation payloads or passwords. Protect the backup and evidence directories.

Synthetic regressions also include independent schemas, keyless duplicate rows,
arrays, exact numerics, bytea, large objects, preserved simulations/annual JSON,
ordinary users, affiliated supervisors, activation/history floors and legacy
sessions. The fixed targeted runner is:

```bash
bash scripts/test_supervision_schema.sh --global
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  bash scripts/test_supervision_schema.sh --global
```

These tests validate storage and preservation. The follow-up still requires
legacy saved-work API/UI and full frontend integration gates in subsequent steps;
schema preservation alone is not a claim that the complete feature is deployed.

## Final enforcement at the later cutover

After the compatible application/operator workflows are deployed and every
supervisor conversion is acknowledged, the migration owner runs, on the same
protected connection:

```bash
PGSERVICE=elettra-release-owner psql -v ON_ERROR_STOP=1 \
  -c "SET elettra.global_supervisors_ack='enforce-global-supervisors'" \
  -f ops/enforce_global_supervisors.sql
```

This explicitly acknowledged transaction checks current and authenticated owner
identities, uses bounded lock/statement waits, locks user writes while validating,
and installs `users_global_supervisor_check`. It fails atomically if an affiliated
supervisor remains. It performs no account conversion, revocation, event insertion,
provenance backfill or data deletion; reruns preserve all rows. Ordinary users
still require valid agencies. Missing/wrong acknowledgement and application
credentials and a missing storage expansion are refused. This command is not
executed against a deployment as
part of step 2. Final enforcement cannot replace the audited operator workflow's
mandatory atomic audit, provenance capture and session revocation.

## Verification recorded on 2026-11-29

The final targeted schema/guard/packaging suite passed **114 tests on PostgreSQL
18 and 114 on PostgreSQL 16**, with one dependency deprecation warning per run.
The complete backend run passed **1968 tests, 74 skipped, five warnings**; skips
require optional private/scientific/provider configuration. The final targeted
runs also cover the subsequently hardened copy-volume guards and final-cutover
prerequisite. Final offline copy-runner checks then passed **17 tests**, including
private error-output redaction and refusal to overwrite existing evidence. No
application/auth behavior was added after the complete run.

The real compiled-frontend/API/PostgreSQL/MinIO integration passed **18 desktop
and mobile cases** with the expanded schema and restricted runtime grants. Those
cases verify existing agency-affiliated client flows; global authentication and
UI remain pending the subsequent steps. Only external provider boundaries are
doubled; no actual scientific solver workload is claimed.

A fresh protected backup of the local PostgreSQL 18 database was actually restored
into an owned isolated container. Full typed-content comparisons passed for
**31 original tables and 20,961,236 rows**, plus foreign keys, sequence state and
large-object metadata/pages. Reapplying migration 016 passed the same checks.
No original row changed; the only new table remained empty and no historical
role/agency was backfilled. Backup/migration fingerprints and private before/after
manifests were retained outside Git. The original local DB still has no migration
016 or provenance table, and the existing local app services stayed healthy.

An actual offline synthetic Docker context/export probe included both new SQL
files and excluded development scripts and secret/configuration canaries. Workflow
YAML/native-probe syntax and document links were checked. No native release image
was published, no supervisor was converted and no live finalization or retention
job was executed. Restored-copy containers and their data volume were removed.
