# Work and simulation activity (step 5)

The application records work history through `WorkAuditSession`, the synchronous
session class used by the production async factory. Authentication binds a
server-generated request/operation ID and a verified user, role, agency and
session snapshot. The frontend does not supply event identity or audit metadata.
Workers use the same factory and identify lifecycle transitions as `system`.

## Captured writes

| Resource | Events |
| --- | --- |
| Bus models, physical buses, depots/custom locations | `work.created`, `work.updated`, `work.deleted` |
| Vehicle blocks and their structures, including the sequential planner | The same actions on the logical block |
| Auxiliary trips and shared GTFS routes/trips/stops | The same actions; shared data has no private owner |
| Annual analyses, assumptions and saved results | The same actions on the annual analysis |
| Existing optimization/prediction runs | Work deletion and supported name changes |
| Accepted simulation request | One `simulation.submitted` for its physical runs |
| Each physical simulation | `simulation.started`, `simulation.completed` or `simulation.failed` |

Internal stop writes associated with a depot are folded into the depot event.
Deleting a bus model records its contained physical-bus deletions in the same
transaction; deleting a block records predictions removed by database cascade.
Child-structure edits record the owning block even when no scalar
block column changes. The existing planner request-ID retry returns the saved
block without creating a second success event.

Changed fields contain only mapped field names (or logical `structures` /
`location`), never previous/new values from specs, programmes, annual features,
simulation inputs/results, error messages or request bodies. Simulation failure
reasons use server-controlled codes; exception text remains outside audit events.
The event table's existing metadata-size constraint remains mandatory.

## Transaction and retry behavior

Flush hooks collect changes, including early/autoflush operations. The outer
commit first flushes business rows and then inserts events on the same database
connection and transaction. Savepoint rollback restores the prior event buffer;
outer rollback discards it. Multiple flushes coalesce into one work action per
resource per transaction. A newly created and deleted resource in that
transaction has no committed work event.

An unavailable audit insert returns HTTP 503 and rolls back the business write.
Background tasks are scheduled only after the submission commit. The explicit
Mean/Q95 basis endpoint saves its source references before that same commit.
There is no best-effort in-memory delivery queue.

Lifecycle deduplication keys derive from run kind, ID and transition. Database
row locks protect state transitions. Worker claims lock pending rows; a duplicate
claim does not reopen terminal work or fail an already claimed job. Committed
terminal states cannot transition back to running or to a different outcome.

One request can create many runs. Submission metadata contains the total and at
most 64 typed run IDs; all physical runs retain `audit_operation_id`, including
the remainder of a large batch. Independently executed Mean/Q95 runs and internal
predictions created by an optimizer share that operation. Internal predictions
do not invent another user submission. Operator weather recalculation explicitly
uses a system context and a fresh operation; saved analysis updates and rollback
are recorded as system work.

## Recorded agency and recovery

New prediction/optimization runs and annual analyses receive their agency
snapshot before INSERT. New annual analyses and annual prediction runs inherit
their source's recorded agency where available. An optimizer's child predictions
inherit its recorded agency. Later agency changes do not relabel those rows.
Legacy null agency/operation fields stay null; reading or updating old work does
not backfill them or fabricate prior events.

The first committed running transition fills `started_at`; terminal transitions
set `completed_at` using the database clock. Persisted events retain their owner
and agency snapshots after work or account deletion. Restart recovery closes pending/running rows with
`simulation.failed`, `actor_kind=system` and `reason_code=api_restart`; a pending
run interrupted before execution has no invented start. Worker-process failures
use `worker_failed`; calculation failures use `calculation_failed`. Repeated
recovery or already persisted transitions do not create duplicate events.

## Migration and verification

Apply [014_simulation_audit_operation.sql](../db/migrations/014_simulation_audit_operation.sql)
after migration 013 when preparing the later deployment. It adds nullable,
indexed `audit_operation_id` columns to the two run tables and immutable-update
guards, with no history backfill. Startup/readiness and operator preflight now
require both migrations. Fresh initialization embeds the same canonical SQL.
This implementation does not apply either migration to a running deployment.

Run `scripts/test_supervision_schema.sh --work` for disposable PostgreSQL tests
covering schema/init parity, real restricted-role work/submission transactions,
bounded batches, lifecycle/recovery, savepoints, failure rollback and authenticated
HTTP writes. The complete backend suite also includes these regressions when
its explicitly disposable database variables are configured.

Raw SQL and external import scripts are outside the ORM collector. Future
business bulk writes must load affected roots or explicitly call
`record_work_change` for their logical parent; they must not bypass this factory.
[Supervision query APIs](supervision-api.md) are implemented in step 6. The
frontend and physical retention cleanup remain later steps of the
[combined implementation contract](supervision-contract.md).

Verification on 2026-11-27: 88 targeted tests passed on disposable PostgreSQL 18;
the complete backend suite passed on isolated PostgreSQL 16 with 1810 passed,
79 skipped and five warnings. Skips require datasets or configuration absent
from that isolated environment. No deployment databases or external providers
were used, and no release, push or deployment was performed.
