# Initial personal workspaces for existing accounts (step 7)

The offline command populates the workspace tables from migration 019. Migration
`020_workspace_backfill_decisions.sql` adds its operator-only journal. Installing
020 creates an empty table. Population requires a separate explicit command.

Each existing analyst, viewer or administrator with a valid legacy company gets
one initial personal workspace. Users at the same company get distinct workspace
IDs. A supervisor retains the global account. The command preserves roles,
credentials, recovery bindings, sessions, preferences and historical company
snapshots. It adds neither a second company nor administrative authority.

## Attribution and exceptions

The command repeats the [source inventory](workspace-preflight.md) on each batch.
It checks the proposed owner/company against the initial workspace and queries the
legacy ownership predicates on the same database snapshot or locked sources.

| Evidence | Decision |
| --- | --- |
| Direct ownership and all private dependencies agree | Record the typed association with the initial workspace |
| Indirect evidence also passes the legacy access check | Accept if all private dependencies can be assigned to the same workspace |
| Bus-less shift inferred from a run, contradictory owner/company, malformed or dangling reference | Keep the original record and journal its unassigned disposition |
| A private dependency is unassigned | Keep dependent records unassigned, including cycles |
| Official GTFS trip or shared stop | Keep the common catalogue reference |
| Previously recorded disposition disagrees with current evidence or a surviving link | Stop the batch for operator review |

For example, an analyst can own a bus that historically referred to another
person's model. The bus stays in the original table, with its original owner and
model ID. The single-company API continues to return the bus exactly as before.
The new workspace has no link to that bus and gains no access to the other model.

The policy checks embedded shifts, predictions, analysis/model IDs and private
trip/stop dependencies. For a v1 shift programme it checks depot IDs and compares
embedded service and connection IDs with the saved trip structure. Connection
endpoints and route must match the auxiliary trip. Unsupported programme shapes
and additional identifier-bearing simulation metadata outside the supported
projections receive `embedded_references_require_review`. The check includes
saved prediction context/summary, optimization inputs/results, annual features
and revision snapshots. It conservatively flags identifier-like keys and UUIDs.
Artifact contents and opaque scientific outputs are never used to prove access.

Every assessed account and private resource gets a journal row recording the
policy version, subject ID, classification, disposition, reason codes and any
assigned workspace ID. The command only inserts decisions. Previously committed
records and timestamps survive reruns. Audited correction of a disputed mapping
requires a separate operation. Deleted source records retain their journal
history without resurrecting business data. Only the migration owner should
have access to this journal. It is excluded from the application API.

## Operating on an approved database

Use an explicitly selected, quiesced database and the migration owner with
migrations 018, 019 and 020 installed. Supply its DSN through the protected
environment variable `WORKSPACE_BACKFILL_DATABASE_URL`. The command does not
load the application's DSN. Always rehearse on an isolated restored copy and
measure duration and exception counts before scheduling a deployment.

```bash
python -m scripts.workspace_backfill
python -m scripts.workspace_backfill --apply
```

Complete this checkpoint before the first workspace-scoped business write. Once a resource has its own workspace stamp, the legacy mapper reports `legacy_checkpoint_after_workspace_writes` and preserves its existing mappings.

The first command previews aggregate counts in a repeatable-read, read-only
transaction. The second commits batches of up to 50 owners by default. Preserved
exceptions and skipped accounts form one additional group. A whole owner's
accepted dependency graph and its journal entries commit together. The command
continues until it has recorded all current decisions. A matching workspace/link
created earlier can be reused. Preferences, including an existing last-used
workspace, stay intact.

Each write transaction obtains the same advisory lock as the 019 mapper, takes
SHARE locks on the source tables and SHARE ROW EXCLUSIVE locks on the metadata
tables, then checks schema, grants, source evidence and earlier decisions under
READ COMMITTED. An active conflicting writer causes a fast failure. Readers can
continue. Keep application writers quiesced across batches and until the final
cutover check. After an interruption, rerun the same command. A failed batch
rolls back and earlier commits remain. A fresh preview also detects legacy writes
made after a completed pass.

The output gives counts and reason codes. `pending_decisions` counts current
subjects still to record. `deleted_subjects_retained` counts records preserved in
the journal after deletion of the original subject. Exit status 1 signals an
incomplete or blocked run. `complete` describes the requested preview or
population run. Any preserved-unassigned records still require a reviewed
disposition before changing access. Detailed IDs and raw source data stay out of
stdout, Git and releases. Use `--help` for bounded batch, inventory and time limits.

## Backward compatibility

Through step 7 the old application continues to use its existing tables and API.
The backfill writes only the new workspace, link and journal tables. A legacy
client may use a pre-existing session, log in again, read or edit its own records
and continue to see historically accessible unassigned work. New legacy writes
are inventoried on the next pass. A change that contradicts a recorded assignment
requires review before proceeding to workspace-scoped access.

This guarantee covers the **single-company expansion period**. Once two personal
workspaces for one account hold business data, a single-company backend filters
by user and could combine those data. At that point rollback requires a
workspace-aware backend or a controlled unavailable state. The switch to scoped
reads will also need to account for historically accessible unassigned records.
Step 7 does not enable scoped reads or certify that future cutover. The legacy
agency-to-account delete cascade remains scheduled for step 18.

## Final historical access reconciliation

The v1 journal remains reproducible across retries. Its dependency classifications
also flag opaque saved identifiers and incomplete historical relationships. At
cutover migration 024 uses the original API read rules to restore each eligible
record to its reader's initial workspace. A missing optional bus model, a VECTO
release identifier or another account's reference to a shift cannot by itself
remove the original reader's access. Per-account verification and the required
migration order are in the [rollout guide](workspace-verification-rollout.md).

## Verification

```bash
bash scripts/test_supervision_schema.sh --workspaces
bash scripts/test_supervision_schema.sh --workspace-legacy-main
```

Repeat with `SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine` for PostgreSQL
16. The default uses PostgreSQL 18. Both modes own a disposable database. The
legacy mode exports the local pre-workspace main (`eb1d11a`) and exercises its
actual FastAPI routes and schema readiness against the populated schema. Only
the migration SQL and operator subprocess come from the new checkout.

On 2026-12-11 the expanded workspace suite passed all 194 tests on PostgreSQL 16
and all 194 on PostgreSQL 18. The frozen-main HTTP compatibility test also passed
separately on each version. The fixtures included an already authenticated
session, two users of one company, editable fleet data, an accessible legacy bus
with a foreign model, audit history, a large object, malformed metadata and
interrupted batches. Deployment-specific exception counts, lock duration and
artifact verification require a rehearsal on the approved restored database.
