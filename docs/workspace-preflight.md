# Workspace migration preflight (step 5)

This command implements the read-only assessment in the
[workspace documentation](personal-workspaces-contract.md#migration-preflight-and-exception-policy).
It inventories ownership/reference metadata; it does not assign workspaces,
repair records, authorize data access or certify a deployment as migration-ready.
No workspace API or data backfill is part of this step.

## Explicit source and bounded execution

Provide `WORKSPACE_PREFLIGHT_DATABASE_URL` through the operator's private
environment. There is no API DSN fallback, command-line password, dotenv/config
loading, application startup or background-job reconciliation. Use an approved
PostgreSQL source and a read-only login with SELECT rights on the inspected
metadata. No service memberships or grants are created by the command.

```bash
python -m scripts.workspace_preflight
python -m scripts.workspace_preflight --private-report /var/tmp/workspace-assessment.json
```

The connection defaults to read-only and the assessment uses a PostgreSQL
`REPEATABLE READ READ ONLY` transaction. It uses qualified tables, a catalogue-only
search path, a one-second lock timeout, bounded cursors and defaults of 10 seconds
per statement, 120 seconds overall, 250,000 private resources and 1,000,000 source
rows/links. Metadata reference payloads are capped at 64 KiB in SQL before they
reach Python. Explicit CLI limits are bounded; exceeding a limit aborts the
assessment. No DDL, writes, presence update, SMTP, model loading or object-store
request is performed. RLS-enabled, missing and nonordinary source relations are
rejected because their contents cannot be treated as a complete source inventory.

Success exits 0 and writes an aggregate JSON summary with `complete: true`.
`automatic_assignment` and `migration_ready` remain false even with no anomalies.
An incomplete run exits 1 with only `workspace_preflight_incomplete` on stderr;
it publishes no partial successful summary or report. Database/provider errors,
SQL parameters, source credentials and report paths are not echoed.

## Evidence and classification

The fixed inventory reads account UUID/role/company, agency IDs, private models,
buses, depots, shifts, predictions, optimizations, annual analyses, weather
revisions, auxiliary trips/private stops and preserved supervision provenance.
It follows relational and allowlisted JSON references, including the analysis
owner marker, analysis configured shifts/model, optimization shifts and prediction
lists/maps, revision predictions and elevation-job owner markers. Referenced
official GTFS remains shared reference data rather than a new private resource.
Shift/prediction/stop child links are checked while scanning them. Full business
JSON, names, email, passwords, model/results blobs and historical event contents
are not loaded. Object-store contents and unrelated JSON/result fields are outside
the assessment's declared `database_metadata_only` scope.

Evidence is propagated conservatively across dependencies, including cyclic
analysis/prediction and shift/auxiliary-trip links. Bus-less shifts can receive
candidate evidence from runs referencing them. Private dependencies with malformed
or dangling references cannot make a parent safe. Historical agency disagreement
with a current association is reported; no snapshot is rewritten. Supervisors and
missing/invalid owners cannot become ordinary workspace owners.

| Classification | Meaning |
| --- | --- |
| `resolved` | Examined evidence identifies one existing ordinary owner and company consistently; still a candidate, not an authorization grant |
| `missing` | Evidence is insufficient to identify the owner/company |
| `conflicting` | Different owner/company witnesses contradict each other |
| `invalid` | Malformed/dangling identifiers, invalid metadata/dependencies, invalid owner role or missing referenced company |

`derived_owner_requires_policy` distinguishes indirect attribution from direct
ownership. The later migration must validate the accepted mapping policy and
current access before exposing a previously inaccessible legacy row. Reasons
may overlap, while each resource has exactly one classification. Existing IDs,
rows, roles, relationships, credentials, history and results remain untouched.

The default output contains only policy/schema labels, role/resource/classification
counts, reason codes and scanned-row/link counts. No UUID, address, name, raw JSON,
digest, DSN or credential appears in that summary. The schema labels only indicate
the presence of optional verification/workspace tables; they are not a full
runtime schema/grant readiness check.

The optional operator report includes sorted private resource IDs, direct/source
evidence, bounded conflict witnesses, dependency IDs, candidate mappings and a
metadata fingerprint. Propagation keeps two deterministic owner/company witnesses
per node, sufficient to establish a conflict; source evidence/dependency links
remain available for operator analysis. The file is created exclusively with
mode 0600 outside Git, cannot overwrite an existing file or follow a target
symlink, and is never a public CI artifact. Keep it out of release images, source
control, ordinary API responses and telemetry. A report is evidence for review,
not an executable repair plan.

## Dedicated verification

```bash
bash scripts/test_supervision_schema.sh --workspace-preflight
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --workspace-preflight
```

The runner owns a disposable loopback PostgreSQL database with bounded tmpfs and
at most eight CPUs. Tests use synthetic data, typed before/after fingerprints,
real restricted read-only roles, invalid/cyclic/foreign references, privacy,
limits, RLS/missing storage, private file creation and CLI connection settings.
No running application database is inspected or migrated by these tests.

Recorded local verification on 2026-12-11: 40 dedicated/unit/SQL/container-context
checks passed on PostgreSQL 18 and the same 40 passed on PostgreSQL 16. The local
CLI `--help` smoke also passed. No institutional mail, application DB inspection,
application migration, image build, service restart or remote publication ran.

Step 6 prepares empty workspace schema. Population, durable mapping decisions and
legacy exceptions belong to step 7; source evidence must be rechecked then because
preflight does not prevent later application writes.
