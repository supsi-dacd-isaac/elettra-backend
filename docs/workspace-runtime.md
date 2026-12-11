# Workspace API

Enable the personal workspace API using the boolean setting
`personal_workspaces_enabled` after installing its schema and populating initial
workspaces. The default is false. The API database login needs the restricted
`elettra_workspace_api` group in addition to its existing application grants.

| Operation | Behavior |
| --- | --- |
| GET /api/v1/workspaces | Owned companies, workspace IDs and a validated default |
| POST /api/v1/workspaces | Add a catalogue agency using `{"agency_id":"…"}`. Concurrent repeats return the same personal workspace |
| GET /api/v1/workspaces/current | Resolve the explicit `X-Workspace-ID` header for the authenticated owner |
| PUT /api/v1/workspaces/preference/{workspace_id} | Remember an owned default for a future view |

The client supplies an explicit header on each scoped request. Tabs can select
different companies independently. Adding a workspace or saving a preference
preserves credentials, roles, legacy affiliation and session identity. Accounts
missing their initial workspace receive an unavailable response. Administrative
authority currently uses the server-controlled admin role and legacy assigned
agency, independently of self-service company selection. Supervisors use the
global read-only supervision surface.

## Planned company removal

The [workspace removal documentation](workspace-removal.md) records the agreed
follow-up. Any owned empty workspace will be eligible, including the first
company, while at least one company remains. The current API table above
describes the implemented endpoints. Database protections, the removal API and
account/session compatibility are separate implementation steps.

## Operational resources

Migration 021 adds an immutable workspace stamp for newly created fleet, depot,
shift and private GTFS records. Row policies use that stamp or the accepted 019
link for historical rows. Migration 024 gives each additional historically readable
record its original reader's workspace. Saved result metadata and references
retain their content. A reference in a result confers no access to its target. The
documented exception exposes a historical bus with a foreign model, read-only,
in the original owner's initial workspace when the 020 journal records the
historical bus and original account. The original bus and model IDs are preserved.

The authenticated runtime binds the workspace to every transaction on the
request's database session, including transactions opened after commit. A
privileged connection bypassing row security is rejected. Keep the runtime
login separate from the database owner. Catalogue readers see official GTFS for
the selected agency. Existing authority to edit common reference data still
comes from the administrator's assigned agency. Model and bus names remain
unique within their workspace. Private child reads and writes follow their
parent, including trip structure and elevation generation. Installing the SQL
does not enable application workspace mode.

## Simulations and background work

Migration 022 covers predictions, optimizations, annual analyses, weather
revisions and the elevation cleanup queue. Submission records the workspace in
the same transaction as the job. Trip predictions inherit visibility from the
run and trip. Database checks validate related shifts, models, runs, analyses
and charging stops, including references in optimization settings. Cleanup
records keep their original workspace after the auxiliary trip is deleted.

A worker starting a new session resolves its workspace from the accepted job
ID. A batch requires every ID to resolve to the same workspace. Polling and
result endpoints use the workspace in the request. For example, an analyst
can start an optimization for company A, switch to B and continue working.
The worker finishes under A and the result appears when the analyst selects A
again. Another analyst who selects A has a separate personal workspace.

Restart recovery and weather revision maintenance process each assigned workspace
in its own transaction. Historical jobs without an accepted assignment retain
their stored status for operator review. An explicit recalculation of an
unassigned analysis reports the missing assignment. Weather resolution uses
the depots available in the analysis workspace.

New work and simulation audit events include the workspace ID. Global read-only
supervision exposes the assigned workspace on work records and retains original
agency snapshots and transition evidence. Historical events retain their original
metadata. Account logins and agency administration retain their account context.

Use `scripts/test_supervision_schema.sh --workspace-runtime` for API, isolation
and worker tests and `--workspace-legacy-main` for the pre-workspace application
against the expanded schema. Both runners use disposable PostgreSQL data.
Deploy the paired frontend with the workspace header and verified registration.
Migrations 023 and 024 finalize account eligibility, protect the original agency
reference and reconcile historical readers. The [coordinated rollout guide](workspace-verification-rollout.md)
describes when to enable workspace mode and how to preserve additional workspaces
and outstanding mail during rollback.
