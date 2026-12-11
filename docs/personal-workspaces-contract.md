# Personal workspaces and account lifecycle

An account owns one private workspace per selected transport company. This page
records the implementation sequence, ownership rules and treatment of legacy
data. See the [operator deployment guide](workspace-verification-rollout.md)
and [workspace API](workspace-runtime.md).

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

The agreed [workspace removal follow-up](workspace-removal.md) allows removal
of any empty workspace, including the registration company, while preserving
at least one owned company. Its implementation is tracked separately below.
Sharing, invitations to another person's workspace, copying configuration and
multiple workspaces for the same account/company pair are outside this iteration. Administrative account invitations described below do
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

Migration 023 replaces the original cascading `users.company_id` foreign key
with `users_initial_agency_fkey` using `ON DELETE RESTRICT`. The stored
affiliation preserves historical identity, existing administrator scope and
credential bindings. Historical snapshots keep their own agency evidence.
The current company screen supports adding a company. The
[removal follow-up](workspace-removal.md) defines how a removable account
reference, credential compatibility and historical data protection must be
implemented before company removal becomes available.

After several workspaces contain data, an old user-only backend may mix their
private contents. Rollback therefore requires a compatible workspace-aware implementation
or a controlled unavailable state; it cannot simply restart that old backend,
flatten contexts or drop new columns/tables. Preserve new work and pending proofs
through a documented, tested rollback. No partial feature is a release candidate.

## Verification and recovery adaptations

The [verification storage](email-verification-storage.md) and
[mail transport](email-verification-mail.md) separate account verification and
password recovery. Verification lasts 24 hours and recovery lasts 15 minutes.
Both use the stored account UUID, current identity and credential generation.
The original affiliation stays in the version 1 credential binding. A workspace
switch leaves these values intact, so encrypted jobs and links accepted before
cutover keep their original authority and deadlines.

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
| 11, completed | Frontend | Company selector, cache/draft/request lifecycle and independent tab contexts |
| 12, completed | Frontend | Settings company list and personal workspace addition |
| 13, completed | Backend | Verification/recovery binding, worker, schema/grant and compatibility adaptations |
| 14, completed | Backend | Pending registration/context/completion and atomic first workspace |
| 15, completed | Backend | Reissue/quotas, email change, administrative creation and account recovery coherence |
| 16, completed | Frontend | Registration receipt/reissue, first-company choice and four-language copy |
| 17, completed | Frontend | Password/completion/profile flow and safe in-memory proof lifecycle |
| 18, completed | Backend | Coordinated final transition, retired single-company dependencies and compatible rollback |
| 19, completed | Both | Isolated migration/preservation/integration tests, complete relevant suites, build and bundle gates |
| 20, completed | Both | User guide, API/configuration, legacy-exception and coordinated rollout/rollback documentation |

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

### Local verification on 11 December 2026

| Gate | Result |
| --- | --- |
| Complete backend suite, disposable PostgreSQL 18 | 2,652 passed, 74 skipped |
| Migration and account compatibility | PostgreSQL 16 and 18 exercised. The cutover preserves the existing session and original bus, and refuses an incomplete initial workspace assignment |
| Compiled frontend, API, restricted SQL role and Mailpit | Registration, delivery, confirmation, login, adding and switching company passed on PostgreSQL 16 and 18 |
| Existing live integration suites | 20 CAPTCHA/supervision checks and 6 password-recovery checks passed across desktop and mobile |
| Frontend unit suite and build | 1,200 passed. Production and local builds succeeded. All 19 guide checks passed after the documentation update |
| Source browser suite | 1,650 collected. On the full run, 1,573 passed directly, 4 passed after retry, 1 failed and 72 were skipped. The corrected profile fixture and all retry cases passed in a targeted 10-case rerun |
| Compiled browser suite | 262 collected. On the full run, 260 passed directly, 1 passed after retry and 1 failed. Both navigation checks passed after synchronizing their assertions with the requested data, including four corresponding source cases |

The browser suites recorded zero unexpected API proxy connection failures.
All checks used synthetic data and local test services. Private staging and
production rehearsals, institutional SMTP, release candidates and deployment
remain separate operator steps. [Coordinated rollout and rollback](workspace-verification-rollout.md)
