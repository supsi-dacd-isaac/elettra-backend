# Personal workspace storage (step 6)

Migration `019_personal_workspaces.sql` prepares the optional expansion described
in the [workspace documentation](personal-workspaces-contract.md). It adds empty
workspace, resource-link and preference tables plus one expansion-state row.
It does not create workspaces for existing accounts, assign business data,
change credentials/company/roles, activate APIs or install a running service.
Those remain the following steps. Do not apply this partial feature to a running
application deployment.

## Schema and preservation

Apply only as the migration owner after the complete verification foundations
through 018, during a later coordinated operation. The migration is transactional
with five-second lock and thirty-second statement deadlines. Partial installation
or another lifecycle state fails closed. Reapplication preserves existing data
and the installation timestamp; it never backfills users, replaces mappings or
reclassifies users as legacy. Runtime processes never run this SQL automatically.

| Table | Purpose |
| --- | --- |
| `personal_workspaces` | Immutable UUID, ordinary owner, catalogue agency and creation time; unique owner/agency pair |
| `workspace_resource_links` | One immutable private-resource mapping, with workspace/owner composite FK and typed FKs to the actual resource |
| `personal_workspace_preferences` | Last-used workspace hint; composite FK guarantees it belongs to the preference owner |
| `workspace_schema_state` | One immutable version-1 `expansion` record; records preparation without activating workspace behavior |

The association table covers models, buses, depots, shifts, predictions,
optimizations, annual analyses, weather revisions, auxiliary trips and private
stops. Its kind/UUID must match exactly one typed target column. A resource can
belong to only one workspace; a foreign or missing target cannot be substituted.
There is no resource copying, shared-membership table or reverse cascade into
the original business records. Workspace/owner identity and mappings cannot be
rewritten through UPDATE. Creation/mapping timestamps must be finite and within
the inserting transaction's clock interval.

Existing ORM business projections, rows, original constraints and indexes remain
unchanged. New associations live alongside the originals, enabling a transition
without adding columns to every existing model or making an unmigrated database
unreadable. The canonical/init schema includes the exact incremental SQL block;
regeneration and incremental/fresh-install parity are tested. Empty-install SQL
is not an upgrade or replacement for an existing database.

## Integrity now and enforcement in later steps

Workspace creation rejects supervisors/nonexistent owners. Two accounts may own
different workspaces for the same company; one ordinary account may own one for
each of several companies. A preference cannot point at another user's workspace
or change its user identity. Preference changes never update `users.company_id`
or the recovery generation.

Mapping guards reject a mismatch with an existing direct owner or immutable
run/analysis company snapshot. Official GTFS trips and stops used by official
trips cannot be assigned as private workspace resources. Deferred checks reject
different workspace assignments for already-mapped relational neighbours,
including bus/model, shift/bus, runs, analysis/revisions and private trip/stop
links. Checks are scoped to the inserted resource and incoming references.

Mapping INSERTs are serialized with a transaction advisory lock. They require
`READ COMMITTED`: a transaction using an older repeatable snapshot cannot evade
the deferred check by hiding another mapping's commit. Concurrent conflicting
assignments have at most one winner. Mapping is an operator migration task here,
not a new API capability. Use bounded transactions and statement deadlines in
the later mapping tool.

This foundation does **not** infer authority for indirectly owned or unassigned
legacy rows. The restricted mapper is a trusted operator principal; step 7 must
admit mappings using the preflight/evidence policy. An unmapped neighbour is not
proof that the linked resource is safe. Full dependency closure, embedded JSON,
mutations of original business references and workspace-scoped name uniqueness
remain steps 7/9/10 enforcement requirements before runtime activation. The
existing user-wide bus/model name constraints are intentionally preserved during
expansion. New CRUD must not expose partial mappings or fall back to user-wide
queries.

Deleting an original resource removes its association only; removing an
association has no FK path to delete the original resource. An owner deletion
can remove its workspaces/preferences/links through their FKs. The new agency FK
uses RESTRICT. The **existing** `users.company_id` cascade into accounts is still
present for compatibility and must be retired in step 18; this expansion alone
does not make every legacy agency-deletion path safe. Workspace deletion is not
introduced as a user operation.

## Restricted identities and optional readiness

The migration creates unprivileged NOLOGIN groups, without creating logins,
granting memberships or changing existing application/service grants:

| Group | Scope |
| --- | --- |
| `elettra_workspace_api` | Read new metadata, create ordinary personal workspaces, insert/update an owned preference tuple; cannot assign resources, rewrite identities or change expansion state |
| `elettra_workspace_mapper` | Read required ownership/reference IDs, insert workspace identities and immutable resource links; cannot change existing business data, credentials, preferences or lifecycle state |

Both groups can read only user ID/role, not email/password columns. Mapper source
reads are explicit column grants. Neither group receives business writes,
schema creation, ownership, grant options or recovery/verification privileges.
Do not grant the mapper group to the web API as a shortcut for future data CRUD.
Runtime permissions must be expanded with the corresponding scoped APIs later.

The shared startup/readiness catalogue now recognizes optional 019:

- Absent workspace storage remains supported with the existing pre-workspace
  application behavior. No new enabled flag or application endpoint is wired.
- Installed storage must match exact types, defaults, pinned checks, FK actions,
  indexes, invoker guards, deferred timing and safe group privilege profiles.
  Partial or weakened storage fails even when the feature is not active.
- `validate_workspace_storage(..., principal='api'|'mapper')` additionally checks
  the exact effective current/session identity and expansion singleton. An
  operator can inspect shape with `principal=None`, which does not certify that
  privileged owner as a safe runtime identity.

Checks perform SELECTs only and sanitize SQL/provider failures. They do not grant
access, seed records, change the active company or populate mappings. Readiness
is schema/grant validation, not migration-data approval. Old binaries may not
validate expanded catalogues; coordinated cutover and compatible rollback remain
required by the [migration documentation](personal-workspaces-contract.md#expansion-backfill-and-final-transition).

## Verification

```bash
bash scripts/test_supervision_schema.sh --workspaces
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --workspaces
```

The fixed runner uses owned isolated PostgreSQL, bounded tmpfs and at most eight
logical CPUs. Coverage includes typed original-value/sequence/large-object/FK
preservation, no data population, repeated application, optional schema,
fresh/incremental parity, catalogue drift, real restricted logins, concurrent
creation/mapping, parent consistency, private ownership, official GTFS rejection,
clock bounds and non-migrating preflight regressions. The shared catalogue change
also runs existing supervision/verification storage regressions.

The preflight uses set-based referenced-trip/stop inventories so common GTFS
tables are scanned for relevant references rather than doing a full repeated
scan for each catalogue row. It still returns only bounded metadata and never
duplicates or modifies the common catalogue.

Recorded local verification on 2026-12-11:

| Check | Result |
| --- | --- |
| Expanded workspace/preflight/supervision/verification-storage gate on PostgreSQL 18 | 178 passed |
| Same gate on PostgreSQL 16 | 178 passed |
| Python/shell syntax, workflow YAML, documentation links and step sequence | Passed |
| Canonical/init regeneration and incremental/fresh schema parity | Passed in the SQL gates |

The counts include the earlier dedicated preflight cases and overlap; they are
not separate totals to add together. PostgreSQL 16/18 report the agency RESTRICT
violation with different exception classes; tests verify the exact constraint
and unchanged account rather than depending on that class. Guard validation also
rejects comment/newline edits that could hide the mapping isolation/lock checks.
The pre-existing passlib `crypt` deprecation warning is unchanged.

No full scientific-backend or frontend suite, image build, real email, application
DB inspection/migration, service restart, push, RC or deployment ran for this
backend storage step. Disposable test containers were removed. Data population
and reviewed treatment of legacy exceptions are covered by the [step 7 backfill](workspace-backfill.md).
