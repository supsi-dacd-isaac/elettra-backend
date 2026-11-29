# Agency-independent supervisor contract

Accepted on 2026-11-29. This is step 1 of the eight-step follow-up to the
implemented CAPTCHA/supervision work. Step 1 changes documentation only.
Steps 2–6 add [storage preparation](global-supervisor-schema.md) and
[global authentication/audit](global-supervisor-auth.md) and
[operator provisioning/conversion](global-supervisor-provisioning.md) and
[global monitoring](global-supervisor-monitoring.md), with the
[paired frontend](global-supervisor-frontend.md) in step 6. Step 7 supplies the
[final verification gate](global-supervisor-verification.md); the coordinated
[local cutover/enforcement](global-supervisor-cutover.md) is completed in step 8.
Both repositories remain on `codex/captcha-monitoring-supervisor`.

This contract replaces the mandatory supervisor affiliation in the
[original contract](supervision-contract.md#2-permissions-and-provisioning).
The local deployment now uses schema 016 and its validated final constraint:
supervisors have no current agency, while ordinary users retain valid agencies.
Existing migration 013–015/activation documentation describes the earlier
baseline; use the step-8 runbook for an already activated installation. The
combined release must include this follow-up and its verification; publication,
staging and production have not been performed by the local cutover.

## Identity and permission invariants

Migration 016 is a non-mutating expansion that temporarily accepts existing
affiliated supervisors. The later audited operator conversion and explicit final
constraint enforce the target database invariant after cutover:

| Role | Current affiliation | Access |
| --- | --- | --- |
| `supervisor` | `users.company_id IS NULL` | Global inspection through the explicit supervision allowlist |
| `admin`, `analyst`, `viewer` | Non-null valid GTFS agency | Existing role, agency and ownership boundaries |

An empty UUID, placeholder agency, invented global GTFS agency or magic tenant
ID is not a substitute for null. Ordinary-user foreign-key behavior remains
unchanged. An ordinary account without a valid agency must fail validation and
authentication; null must never become a wildcard in shared ownership helpers.
Unknown roles remain invalid. The supervisor remains a separate read-only role,
including for its own previously saved work; no calculation, repair, job
submission or business mutation is granted by removing its affiliation.

Public registration still requires a valid agency and creates an `analyst`.
Agency administrators cannot create, promote, edit, reset or demote supervisors.
A supervisor may continue to edit its own name/email/password and log out, but
cannot choose a role or affiliation through profile APIs.

## Creation, promotion, demotion and existing supervisors

Only the operator workflow may create a supervisor directly without an agency,
promote an ordinary account, convert an existing affiliated supervisor or demote
a supervisor. It requires an exact target and an auditable reason.

Promotion clears the current affiliation. Demotion requires an explicitly chosen,
existing agency for the selected ordinary role; it must not silently reuse an old
affiliation. Invalid agency/role combinations, missing targets and storage errors
leave the account and all associated data unchanged.

Role/affiliation changes, revocation of affected sessions and transition events
commit atomically. Login and concurrent operator actions serialize on the target
account. The transition retains the previous affiliation and its label as
historical transition evidence, with operation/target identity and reason;
credentials are excluded. Existing user UUID, password hash and creation time
are preserved. Repeating a completed conversion is a no-op without duplicate
events or additional revocations. No other account is reassigned.

An existing supervisor converted to global scope must sign in again. Its former
agency is removed only from the current account, not from past events, login
snapshots, saved work or their ownership. Previously owned business records are
not transferred, deleted, relabelled as global or made writable by promotion.

## Sessions and audit

New global-supervisor sessions have both login-agency snapshot fields null.
New ordinary-user sessions retain a complete, nonblank, verified agency pair.
Store the role at login (`role_at_login`) to distinguish the new global context
from missing historical knowledge. This snapshot is immutable and informational:
current database identity, role, session validity and route permissions remain
authoritative on every request.

Existing session rows keep their original agency snapshots, identifiers,
expiry, creation and last-seen timestamps. A newly added historical role field
is nullable for those rows; do not infer an old login role from today's account.
Valid legacy session rows remain readable and ordinary sessions remain valid
under the existing binding rules. Only sessions of accounts actually converted
or changed by the operator are revoked for this follow-up. Do not reset activation,
rotate the JWT key or invalidate every user's session as part of this change.

A verified global supervisor is a user actor with a user UUID and role, and a
null actor-agency pair. It is not an anonymous or system actor. Authentication,
profile changes, logout, permission denials and detail auditing must all support
this context without treating it as an unavailable agency or storage failure.

The actor's scope and the inspected resource's agency are independent. A global
supervisor inspecting agency-owned work produces an event with no actor agency
and the real resource agency when known. Account events about a global account
may have no resource agency. Preserve existing event snapshots, action semantics,
redaction, immutable history, deduplication and bounded metadata. Append transition
and revocation events; do not rewrite old events to make their actor global.

## Monitoring API and frontend

Lists and details must include global supervisors without requiring an agency
join. Global users, sessions and actor counts remain visible in unfiltered views
and by explicit user selection. They contribute once to global totals and are
represented separately from real agencies and unknown legacy work attribution.

Agency filters keep their documented meaning: current affiliation for users,
login-time agency for sessions, and resource/work agency for work and events.
A new global login is not attributed to the former agency. A historical login
retains its recorded agency. A detail-read event by a global supervisor can still
match a resource-agency filter. No null context silently broadens a filter or
causes users or saved records to disappear.

Read DTOs accept null only where the new role/context permits it. Preserve
ordinary-account responses, route names, pagination, saved-input/result formats,
retention coverage and read-only inspection semantics. Clearly distinguish a
known global actor from an unknown historical agency.

The frontend shows global supervisor identity in the header and profile, with no
account-agency selector, agency lookup or stale affiliation carried across users.
The agency selector inside supervision remains an inspection filter. Session
validation/cache clearing must handle null consistently; an invalid ordinary-user
context cannot open a workspace. Translate the presentation in all four supported
languages and cover desktop/mobile, reload, cross-tab and account settings flows.

## Entire-database data compatibility

Preservation applies to **all existing database contents**, not only users or a
selection of simulation tables. It includes UUIDs and other identifiers, owners,
relationships, GTFS data, fleet/depot/block programmes, all kinds of saved runs,
trip predictions, annual analyses/revisions, weather and auxiliary data, reference
catalogues, JSON/array/blob values, parameters, results, statuses and timestamps.
Existing object references and stored scientific outputs remain unchanged.

No existing table is dropped, truncated, reinitialized, reseeded or replaced.
Do not regenerate/recompute simulations, coerce legacy JSON into a new format,
repair references, change owners or require resaving old work for it to load.
Available results remain available; genuinely missing/deleted references retain
their previous unavailable behavior. Existing ordinary user workflows must still
load and use the same saved records through their existing API/UI contracts.

There is an explicit attribution compatibility requirement: some old work derives
its agency from its owner's current affiliation. Before clearing that affiliation,
inventory and preserve any evidence needed to keep those saved records readable,
filterable and attributable. Retain derivation provenance separately where needed;
do not fill immutable creation snapshots with a current guess. A former affiliation
must not silently be described as current, and an inner join or lost evidence must
not silently hide old work or move it into the unknown/global bucket. The schema
and API steps must implement and verify this case; a transition audit note alone
is not proof that the existing read/filter flows still work.

The only migration data changes allowed are the identified supervisors' current
affiliation, ending their outstanding sessions, the corresponding new transition/
revocation events, and explicit provenance needed to preserve prior attribution.
Existing business payloads and history remain unchanged. New session columns
leave historical knowledge absent rather than inventing it. Installation and
activation timestamps, history floors, retention settings, existing credentials,
ordinary role assignments and database privilege separation are preserved.

## Required migration and regression evidence

Before applying the migration to an existing environment:

1. Inventory every schema/table, relevant constraints, relationships, sequences,
   grants and extension dependencies. Take a consistent protected backup and
   rehearse a real restoration into an isolated copy. Archive listing alone is
   not restoration verification. Do not include credentials in committed evidence.
2. Apply the proposed incremental migration to the restored copy. Never use the
   destructive initialization script or point a destructive test fixture at a
   deployment database. Stop writers, queue workers and retention jobs for the
   baseline/comparison interval; tests must not race application maintenance.
3. Compare every existing table's full typed row contents and relationships,
   including JSON/results and sequence state, before and after. Counts or a
   sample of tables are insufficient. Document the exact expected delta by
   target/operation: no unexplained changed, missing or added rows are accepted.
   Additive nullable columns and reviewed structural changes are accounted for
   explicitly; they must not conceal a business-data change.
4. Repeat the migration and verify idempotency, with no duplicate transitions or
   history resets. Check fresh-init/catalog/ORM parity, effective runtime and
   maintenance privileges, immutable guards and bounded retention on both
   PostgreSQL 16 and 18. Existing legacy sessions and agency snapshots remain
   interpretable under the updated constraints.
5. After the data-preservation comparison, use isolated test identities to
   exercise old saved simulations, results, blocks, annual analyses and linked
   resources through the API/UI, including legacy attribution that relied on a
   newly global owner's affiliation. Account for test-induced session/audit writes
   separately from migration deltas. No scientific recomputation or live-resource
   repair may substitute for reading the saved record.
6. Run permanent targeted regressions and the complete backend/frontend suites,
   desktop/mobile browser suites, production build, compiled-bundle checks and
   real API integration. Cover provisioning/demotion, missing-agency ordinary
   users, audit atomicity, session replay, role/agency races, truthful filtering
   and global-versus-unknown presentation. Preserve the deterministic version
   mock for no-backend browser tests and investigate unexpected proxy failures.

Unexpected loss, alteration, relationship breakage or loss of access to previously
readable saved work blocks cutover. Do not silently repair or reset the database
to get the gate green. The full comparison runs before startup/API checks that
legitimately write presence or recovery events. Preserve failure evidence and a
reviewed recovery path while traffic remains stopped.

## Software compatibility and rollout boundary

Data compatibility does not mean the current agency-required backend can serve
a global supervisor with `company_id = NULL`. Apply the migration and deploy the
compatible backend/frontend pair in one coordinated cutover; do not serve mixed
backend revisions. Preserve the existing session-auth activation boundary.

A pre-follow-up application pair is not an automatic rollback target. Before any
rollback, prove schema/auth compatibility and retained data access; never recreate
a fictional agency, reset activation or rewrite history as an implicit workaround.
Prefer a forward fix or a verified compatible pair. Retain the backup and restore
procedure without restoring a running database or assuming later writes can be
lost. No release version, tag, publication or environment update occurs in step 1.

## Follow-up steps and commits

| Step | Scope and intended commit | Acceptance |
| --- | --- | --- |
| 1 | Backend docs: `docs(supervision): define agency-independent supervisors` | This accepted contract, linked baseline docs and whole-DB compatibility requirements |
| 2 | DB/backend: `feat(db): support agency-independent supervisors` | Expansion 016, conditional constraints, role snapshots/provenance, ORM/init/preflight, packaged final constraint and isolated whole-data preservation checks |
| 3 | Backend: `feat(auth): support global supervisor sessions` | Login/profile/session/audit handling without an agency; ordinary boundaries preserved |
| 4 | Backend: `feat(supervision): provision supervisors without agency affiliation` | Audited atomic creation/promotion/conversion; explicit valid agency for demotion |
| 5 | Backend: `fix(supervision): include global users in monitoring` | Null-safe DTOs, lists/details/totals and truthful attribution/filter compatibility |
| 6 | Frontend: `feat(supervision): display agency-independent supervisors` | Global identity/profile, consistent cache handling, four languages and inspection filters |
| 7 | Backend/frontend: dedicated test commits | Complete regression gates and restored-copy whole-DB preservation evidence |
| 8 | Ops docs: `docs(ops): document global supervisor cutover`; local update | Verified backup, paired local migration/deployment, existing supervisor conversion and final smoke checks |

Completing step 1 leaves SQL, application code, live accounts, sessions and DB
contents unchanged. Step 2 prepares storage without changing any existing row, and step 3 supports
global authentication without converting accounts. Steps 4–7 supply the operator,
monitoring, frontend and final verification; step 8 completes the local cutover.
All eight follow-up steps are complete locally. The release remains the combined
CAPTCHA/supervision release, with publication/staging/production handled later.
