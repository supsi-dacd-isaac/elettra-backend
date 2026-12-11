# Personal workspaces and account lifecycle (step 4)

Status: target implementation contract, revised on 2026-12-11 on the paired
`feat/email-verification` branches. This documentation-only step replaces the
single-agency account assumption and the implementation sequence in the original
[email verification contract](email-verification-contract.md). Steps 1–3 remain
the existing verification foundations; their storage and mail code still require
the workspace adaptations described below. No workspace schema, preflight
command, API, frontend, migration execution or feature activation is implemented
by step 4. The [step 5 preflight](workspace-preflight.md) is now implemented
separately; its complete report is not permission to migrate or expose data.
The [step 6 storage expansion](workspace-storage.md) prepares empty workspace
tables and exact schema/grant checks. The [step 7 backfill](workspace-backfill.md) implements initial population and a durable record of legacy exceptions.

## Account, company and personal workspace

One account identifies a person through one globally unique normalized email.
Password, email verification, recovery and authenticated sessions belong to that
account. A person does not need another email or login to work with another
company. Keep strip/casefold email identity without collapsing provider aliases.

A workspace is owned by exactly one ordinary account and references exactly one
company in the existing agency catalogue. An account can own several workspaces;
initially enforce at most one workspace per `(owner_user_id, agency_id)` pair.
Two accounts selecting the same agency have different private workspaces.
There is no shared membership, collaborator access or automatic resource sharing.

| Concept | Responsibility |
| --- | --- |
| Account | Person, unique email, credentials, verification, role and sessions |
| Company / agency | Common transport-company reference identity |
| Personal workspace | One account's private working context for one company |
| Active workspace | Validated context of an individual application request/view |
| Last used workspace | Convenience preference; never an authorization grant |

Public registration creates only an `analyst`. The existing ordinary role remains
an account role and governs permitted actions in personal workspaces; workspace
creation/selection does not change it. Adding an agency means creating an empty
personal workspace referencing the catalogue, not creating an agency, importing
another user's configuration or proving employment by that company. Account
settings can add a workspace without granting business-write rights to a viewer.

Do not use `users.company_id` as a mutable active-workspace field. During
transition it can retain its original legacy association only for explicitly
tested compatibility. The final model separates account identity from personal
workspace ownership and selection.

## Registration, login and Settings

1. Request registration with name, email, proposed first company, language and
   Turnstile. Persist a pending intent/outbox without a usable user or workspace.
2. Send the purpose-separated verification link with its original 24-hour expiry.
3. Opening the link only displays context. The recipient explicitly reviews name
   and first company and chooses the password on the completion form.
4. Confirmation atomically creates the verified account and first personal
   workspace, consumes the proof, invalidates competing intents and records the
   intended audit events. Failure creates neither a partial account nor a
   workspace. Do not auto-login or replace an unrelated browser session.
5. Ordinary login authenticates the account. Restore an owned last-used workspace
   or use its initial workspace as the default; validate the choice on the server.
   A missing/foreign workspace cannot become an unscoped data view. An anomalous
   account without an initialized workspace gets a bounded recovery/unavailable
   state instead of another user's or a global workspace.
6. Settings lists the account's companies and lets it add another personal
   workspace. This requires authenticated account authorization, no new email,
   password, verification link or login. Concurrent additions of the same company
   must produce at most one owned workspace with a consistent public result.

The existing registration wire field `company_id` may name the proposed **first
company** in the coordinated target API; it is not an exclusive account
affiliation. Context/confirmation preserve the recipient's ability to review that
choice. An already-active email cannot use public registration to add a workspace;
that belongs to authenticated Settings. The [verification API contract](email-verification-contract.md#target-public-api)
retains its generic receipts and anti-enumeration behavior.

Workspace removal, sharing, invitations to another person's workspace, copying
configuration and multiple workspaces for the same account/company pair are
outside this iteration. Administrative account invitations described below do
not invite anyone into an existing personal workspace.

## Request authorization and switching

Workspace-scoped APIs must resolve an explicit workspace identifier against the
authenticated account and its allowed role before reading or writing private
data. The wire selector is to be fixed with the step 8 API schema; regardless of
header/path representation it is untrusted input, never proof of ownership.
Every linked bus/model/depot/shift/run must belong to the same validated workspace.
Retain generic not-found behavior for foreign and nonexistent resources. Missing
or invalid context fails closed; there is no fallback to an agency-wide or
user-wide query once workspace mode is required.

Account operations, public proof flows and global supervision have their own
explicit authorization boundaries and do not require an ordinary workspace.
Missing company context never turns an ordinary account into a supervisor.

Selection does not change account affiliation, credential generation, email
proofs, role or session validity. Authenticate the person once; validate the
workspace on each scoped operation. Two browser tabs may select different owned
workspaces without changing each other's effective request context. A saved
last-used preference must not silently retarget an open tab or pending request.

The frontend must key private caches and persisted drafts by account/workspace,
invalidate the previous view on switch and cancel or ignore its late responses.
Clear selections, pending UI state and private caches appropriately at logout or
account change. Safe unsaved changes require explicit discard/save handling;
never save them into the newly selected workspace. Keep raw passwords/proofs
out of drafts. The selector is in the upper-right account area; Settings owns
the company list/addition flow. Translate new UI in the four existing languages.

Accepted simulations and jobs persist their owner and workspace before enqueueing.
Workers resolve data using that persisted context, never the user's latest
selection or legacy company. Switching views does not move, cancel, recompute
or relabel an existing job, result or historical event. Polling, exports, economic
and environmental calculations obey the same context and linked-resource checks.

## Private resources and common reference data

Introduce explicit workspace association on private resource roots and enforce
consistent parent/child relationships. Retain owner identity as a separate
security/provenance fact; `agency_id` alone cannot isolate two users of one company.
The final choice of stored versus inherited child associations must enforce this
invariant in both database integrity and API/worker checks.

| Resource family | Migration/authorization requirement |
| --- | --- |
| Private bus models, buses and depots | Direct user ownership plus explicit personal workspace; scope user-defined name uniqueness to that workspace |
| Shifts and structures | Reconstruct context from bus and validated run references; do not assume every shift has a bus |
| Predictions, optimizations, annual analyses and weather revisions | Preserve IDs, inputs, outputs and history; validate all model/shift/run/analysis links within one workspace |
| Private auxiliary trips, stops and elevation work | Reconcile payload markers and referencing private resources; preserve shared GTFS references and artifact identities |
| Official GTFS, common weather, model/manufacturer and other reference catalogues | Remain common references; do not duplicate the full catalogue per workspace or treat a public catalogue row as private ownership |

Inspect indirect reads as well as CRUD: for example, a weather calculation must
not select another user's depot merely because the agency matches. Editing a
personal configuration must not mutate a common reference in a way that changes
other users' private work. Model artifacts, large objects and object-store paths
are part of preservation review; no mass copy or deletion is implicit.

## Roles, administration, audit and supervisor

Keep existing account roles and the global supervisor's inspection-only boundary.
Do not create an ordinary personal workspace for a global supervisor during
backfill or infer one from historical work. Preserve any historical resources
and provenance associated with that account without enabling ordinary writes.

Agency administration requires explicit server-controlled administrative scope,
separate from the set of personal workspaces an account can create itself.
Workspace ownership or sharing an agency is insufficient authority to list,
modify, invite or promote other accounts, or edit agency-wide reference metadata.
Preserve legitimate existing administrative authority through validated legacy
scope during transition; changes to that authority require an explicit controlled
operation. Its concrete representation must be fixed before the step 8 APIs.
Administrative account creation grants an authorized account role and a new
recipient-owned initial workspace, never access to the inviter's resources.

Keep immutable audit events, session login snapshots, original work-agency
snapshots and supervision provenance unchanged. Account login and subsequent
workspace selection are different facts; an agency recorded at login cannot
become the authoritative context of every later action. Extend exact schema,
audit vocabulary and restricted-grant validation coherently for account-only
operations and workspace-scoped actions. Ordinary account-only context must be
explicit and must not acquire the supervisor's global permissions through NULLs.
Monitor users, sessions and workspaces without multiplying a person into several
accounts or treating a switch as a new login.

## Migration preflight and exception policy

The preliminary local inspection found direct and indirect ownership, shifts
without buses, cross-owner model/run references, inconsistent agency evidence,
and unassigned annual analyses/auxiliary trips. These are categories to check,
not production counts, proof of corruption or instructions to repair live data.
The step 5 command must repeat the assessment for each approved source database.

Preflight must use an explicit source, a read-only consistent database snapshot,
bounded statements/locks and aggregate diagnostics. It must not import application
startup that reconciles jobs, update presence, create schema/roles, contact SMTP
or object-store services, enqueue work or apply a repair. A timeout, insufficient
privilege or incomplete inspection produces an incomplete/failing result, never
a migration-ready certificate. Stable ordering and recorded schema/policy version
make the result reproducible for the same source snapshot.

Inspect direct owners, parent/child links, JSON markers and embedded references,
historical agency snapshots and preserved provenance. Validate UUIDs and JSON
shapes before using them. A reference to another user's bus model must not silently
transfer the simulation or grant access to that user's configuration. Historical
agency evidence and current affiliation are distinct facts: current company is
not an invented creation snapshot and conflicting evidence cannot be voted away.

Classify each resource's **owner and company mapping**, with evidence and reasons:

| Class | Default handling |
| --- | --- |
| Resolved | Eligible for the accepted migration policy only when owner, company and dependencies consistently identify one private workspace |
| Missing | Preserve as unassigned legacy data pending supported attribution; no inferred owner or public/global fallback |
| Conflicting | Preserve and report all contradictory evidence; no automatic reassignment, merging, cloning or reference rewriting |
| Invalid | Preserve and report malformed/dangling ownership evidence; block its automatic mapping |

Structural attribution is not authorization. A single owner inferred from an
otherwise inaccessible legacy row does not by itself authorize exposing it.
Derived mappings require the explicit accepted policy and checks against current
ownership/provenance. Validate expected workspace and linked-resource consistency
before treating a root as resolved. A resource whose proved historical company
differs from the initial workspace needs an explicit validated mapping; never
force it into the current company's workspace or auto-add agencies to hide a
conflict.

Missing/conflicting/invalid records remain intact, distinguishable and protected
from ordinary workspace access; retain any existing explicitly authorized
read-only operator inspection. Release requires an explicit disposition for
every exception: supported audited resolution or documented preserved-unassigned
handling. Do not silently drop a row, change its owner, copy another user's model,
broaden access, delete data or recompute results to make preflight pass. Any later
repair is a separate reviewed operation with its evidence and preservation checks.

Default diagnostics contain aggregate counts/reason codes, not addresses, names,
UUIDs, raw JSON, hashes, credentials or private DSNs. Detailed exception mappings
are operator-private artifacts outside Git, public CI artifacts, telemetry and
ordinary API responses. Never commit a database dump or private inspection report.

## Expansion, backfill and final transition

Step 6 prepares additive schema/integrity changes and explicit compatibility.
Step 7 populates one initial workspace per valid ordinary user/company pair and
links only accepted mappings; it must be resumable/idempotent with a durable
record of assignments and unresolved cases. Concurrent application writes must
be quiesced or use a proven coordinated write protocol during final backfill;
preflight alone is not a lock against changes after inspection. Recheck evidence
and constraints at application time and measure lock/backfill time on an isolated
restored copy before scheduling a real cutover.

Preserve pre-existing UUIDs, user credentials and roles, original owner columns,
business values, JSON inputs/results, child links, jobs, artifacts, sequences,
audit events, session snapshots and provenance. Only new workspace/mapping
metadata and explicitly specified schema changes are expected migration effects.
Reject unexplained differences using typed original-column fingerprints and
explicit allowlists for intended metadata changes, not blanket exclusions.

The old `users.company_id` FK has `ON DELETE CASCADE` into the account. Final
transition must remove the assumption that deleting one agency can delete a
multi-workspace identity and all its other work. Define safe account/workspace/
agency deletion relationships explicitly; adding the Settings selector does not
introduce workspace deletion in this iteration. Preserve historical snapshots
independently of current catalogue/account existence.

Step 18 retires single-agency dependencies only after scoped APIs, workers,
frontend and mail/recovery adaptations are ready. Existing exact catalogue
validators can reject additive changes: compatibility must be tested, not assumed.
Update canonical/init SQL, incremental migrations, grants, guards, validators,
packaging and runtime checks coherently at their implementation steps. Determine
the next migration identifier from the repository then; this contract assigns
no new SQL file or live schema version.

After several workspaces contain data, an old user-only backend may mix their
private contents. Rollback therefore requires a compatible workspace-aware implementation
or a controlled unavailable state; it cannot simply restart that old backend,
flatten contexts or drop new columns/tables. Preserve new work and pending proofs
through a documented, tested rollback. No partial feature is a release candidate.

## Verification and recovery adaptations

Keep the [step 2 storage](email-verification-storage.md) and
[step 3 mail transport](email-verification-mail.md), purpose separation, quotas,
24-hour verification lifetime, 15-minute reset lifetime and bounded delivery.
In step 13 adapt their agency/credential bindings, SQL guards, effective grants,
catalogue probes and tests to account/workspace separation. In particular,
`users.password_recovery_generation` and HMAC bindings currently include
`company_id`; selection must not mutate that field or revive/invalidate proofs.
Choose explicit version/compatibility handling for outstanding pre-transition
proofs and encrypted jobs. Never silently accept a weaker old binding.

Email verification attests to the account's current address. Adding a workspace
does not copy legacy/verified status to another identity, require a new proof or
reset credentials. Email change/recovery retain ownership of all workspaces;
their credential/session revocations must not cancel accepted simulations.
Initial registration completion must create account evidence and the first
workspace atomically. Invitation authority comes from explicit administrative
scope, not the inviter's selected workspace or a common agency.

## Implementation commits and acceptance

This is the single current sequence for the combined workspace/verification work.
Each functional commit adds its dedicated regressions; step 19 consolidates the
complete relevant gates. Steps 6/7 prepare and test migrations in isolated
databases; they do not authorize applying them to the running application.

| Step | Repository | Deliverable |
| --- | --- | --- |
| 1, completed | Backend | Original verification contract and paired branches |
| 2, completed | Backend | Optional migration 018, ORM, restricted grants and catalogue probes |
| 3, completed | Backend | Verification mail settings, encryption, templates, worker and maintenance |
| 4, completed | Backend | This revised workspace/account/legacy-data documentation and alignment |
| 5, completed | Backend | Read-only, repeatable migration preflight with evidence classification and private diagnostics |
| 6, completed | Backend | Workspace schema, links, constraints/indexes and tested expansion compatibility |
| 7, completed | Backend | Initial workspace population, accepted resource mappings and explicit legacy exceptions |
| 8, completed | Backend | Owned workspace APIs, request context and controlled administrative scope |
| 9, completed | Backend | Private operational data and auxiliary-trip isolation, preserving common catalogues |
| 10, completed | Backend | Simulations/results/background jobs, audit and supervisor context |
| 11 | Frontend | Company selector, cache/draft/request lifecycle and independent tab contexts |
| 12 | Frontend | Settings company list and personal workspace addition |
| 13 | Backend | Verification/recovery binding, worker, schema/grant and compatibility adaptations |
| 14 | Backend | Pending registration/context/completion and atomic first workspace |
| 15 | Backend | Reissue/quotas, email change, administrative creation and account recovery coherence |
| 16 | Frontend | Registration receipt/reissue, first-company choice and four-language copy |
| 17 | Frontend | Password/completion/profile flow and safe in-memory proof lifecycle |
| 18 | Backend | Coordinated final transition, retired single-company dependencies and compatible rollback |
| 19 | Both | Isolated migration/preservation/integration tests, complete relevant suites, build and bundle gates |
| 20 | Both | User guide, API/configuration, legacy-exception and coordinated rollout/rollback documentation |

Acceptance includes two owners of the same company remaining isolated, one user
switching companies, concurrent additions, tampered/absent context, cross-workspace
object references, two tabs, late responses, unsaved drafts, exports and jobs
finishing after a switch. Also cover all ordinary roles, explicit administration,
global read-only supervision, preflight anomalies, repeatable/resumed backfill,
no unexplained data changes and compatible rollback. Retain verification/reset
race, privacy, replay, legacy-account and scanner-safe link tests.

Use supported PostgreSQL 16/18 and owned isolated data/Mailpit for SQL and
integration gates. Local test processes and children stay within eight logical
CPUs. Frontend browser tests without a backend keep a deterministic
`/api/v1/version` mock and investigate other unexpected requests/proxy failures.
Documentation-only step 4 checks links and consistency rather than rerunning
application suites or adding tests that merely assert wording.

Work remains local. No migration of the running DB, service lifecycle change,
institutional mail setup/send, push, release tag, RC or deployment is performed
or authorized by this documentation step. Keep secrets and private reports out
of Git and build/release artifacts.
