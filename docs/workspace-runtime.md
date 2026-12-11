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

## Operational resources

Migration 021 adds an immutable workspace stamp for newly created fleet, depot,
shift and private GTFS records. Row policies use that stamp or the accepted 019
link for historical rows. Foreign and unassigned resources are hidden. The
documented exception exposes a historical bus with a foreign model, read-only,
in the original owner's initial workspace when the 020 journal records the
ownership conflict. The original bus and model IDs are preserved.

The authenticated runtime binds the workspace to every transaction on the
request's database session, including transactions opened after commit. A
privileged connection bypassing row security is rejected. Keep the runtime
login separate from the database owner. Catalogue readers see official GTFS for
the selected agency. Existing authority to edit common reference data still
comes from the administrator's assigned agency. Model and bus names remain
unique within their workspace. Private child reads and writes follow their
parent, including trip structure and elevation generation. Installing the SQL
does not enable application workspace mode.
