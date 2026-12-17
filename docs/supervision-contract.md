# Supervision, sessions and activity audit contract

Status: version-one implementation contract. Step 2 supplies the
[database foundations](supervision-schema.md); step 3 adds
[authorization and operator tooling](supervisor-permissions.md). Step 4 adds
[session-bound login and account/security activity](auth-sessions.md). Step 5 adds
[transactional work and simulation events](work-audit.md). Step 6 adds
[global read-only inspection APIs](supervision-api.md). Steps 7–10 implement and
verify the frontend/session/full-stack flows. Step 11 adds bounded
[retention maintenance](supervision-maintenance.md), monotonic coverage floors and
the [paired release/restore runbook](captcha-supervision-rollout.md).
Date: 2026-11-27; implementation completed 2026-11-29.
Target branches: `codex/captcha-monitoring-supervisor` in backend and frontend.

This document defines the implemented first version of ELETTRA supervision,
combined with CAPTCHA for a later coordinated release. Its agency-affiliated
baseline is now running locally; release publication, staging and production
remain separate. On 2026-11-29, follow-up step 1 accepted the
[agency-independent supervisor contract](global-supervisor-contract.md), including
whole-database data compatibility. That contract supersedes the affiliation
requirement below for the planned update. Follow-up step 2 prepares
[storage](global-supervisor-schema.md) and step 3 adds
[global authentication/audit](global-supervisor-auth.md). Steps 4–8 and deployment
remain pending.
This documentation change does not modify the running local stack or its data.

## 1. Scope and existing boundaries

The supervisor can inspect all users, agencies and saved work without changing
anyone's work. The first version includes an overview, user/session history,
simulation and annual-analysis exploration, supporting fleet/block resources,
and a chronological activity register. Notifications, impersonation, bulk exports,
full revision history, and recording individual page clicks are outside this
version. If exports are added later, they require their own permission and audit
event; ordinary JSON detail responses are already audited reads.

Existing contracts remain authoritative for ordinary roles:

- `admin`, `analyst` and `viewer` are the current roles. Administration of users
  is scoped to the administrator's `company_id`; it is not global supervision.
- `company_id` references a GTFS agency. Private resources remain owned by an
  individual, including when another user belongs to the same agency.
- Ownership is direct for buses, bus models, depots and runs; blocks inherit it
  through their bus. Annual analyses use the existing owner marker and linked
  runs. See [ownership rules](../app/core/ownership.py).
- Before this work, JWTs carried only `sub`/`exp` and logout only discarded the
  client token. The [session lifecycle](auth-sessions.md) now binds tokens to
  persisted sessions and implements revocation.
- [Authentication counters](auth-attempt-counters.md) are temporary, pseudonymous
  request/failure windows, not a historical login register. Their quotas and
  [Turnstile response contracts](turnstile.md) continue to apply unchanged.

Terminology:

| Term | Meaning |
| --- | --- |
| Actor | Authenticated user, anonymous caller, or system process that caused an event |
| Owner | User whose work is being inspected or changed; may differ from the actor |
| Actor agency | Actor's agency when an event occurred; absent for a verified global supervisor under the accepted follow-up |
| Work agency | Agency captured when the work was created; not a later lookup of its owner's current agency |
| Session | One successful login and its server-side validity record |
| Activity event | A business, account or supervision operation |
| Security event | An authentication rejection, CAPTCHA outcome or permission denial |

## 2. Permissions and provisioning

Add the role `supervisor` as a separate role, not as an administrator subtype.
Authorization must use explicit capabilities: the current helper's implicit
`admin` fallback must never grant an administrator access to supervisor APIs.

| Capability | viewer | analyst | admin | supervisor |
| --- | --- | --- | --- | --- |
| Existing reads within ownership/agency boundaries | Existing scope | Existing scope | Existing scope | Use supervision APIs for private work |
| Create/change/delete private work and start calculations | No | Own work | Existing scope | No |
| Manage ordinary agency accounts and shared GTFS data | No | No | Existing agency scope | No |
| Read all agency/user activity and sessions | No | No | No | Yes |
| Inspect all saved work, inputs and results | No | No | No | Yes, read only |
| Change another user's identity, password, role or agency | No | No | Ordinary accounts in existing scope only | No |
| Edit own name/email/password and log out | Yes | Yes | Yes | Yes |
| Delete own account through `/auth/me` | Existing rules | Existing rules | Existing rules | No |
| Assign/remove the supervisor role or revoke other users' sessions | No | No | No | No |

Provisioning is an operator-only CLI procedure, implemented in step 3. It must
identify the target account explicitly, require a reason, write an audit event,
and revoke its existing sessions in the same transaction as the role change.
No public or agency-administration HTTP request can assign or remove this role.
Public registration continues to assign `analyst`. Self-profile schemas never
accept role, owner or agency changes. Agency-admin schemas allow only the three
ordinary roles; agency admins cannot reset a supervisor's password, edit it,
or demote it. Their user lists exclude supervisors, and detail/update requests
for such accounts return the existing non-disclosing `404` response.

The currently deployed local baseline requires an affiliation for all users. The accepted
[agency-independent follow-up](global-supervisor-contract.md#identity-and-permission-invariants)
replaces this with a null current affiliation for `supervisor` and a valid,
non-null agency for ordinary roles. Migration 016 prepares storage without
converting users; step 3 supports global authentication, while operator
conversion and full monitoring/UI updates remain pending. Do not create a fictitious global agency or change ordinary users'
ownership rules. Preserve existing work and historical agency snapshots when
converting affiliated supervisors; the current agency-required runtime cannot
serve the new identity before the coordinated update.

The supervisor's authenticated application surface is an explicit allowlist:
the new supervision reads, own-profile reads/updates, own-password update, logout,
and existing safe shared catalogue reads. Audit every existing authenticated
route by its effects before allowing it. POST calculations, expensive previews,
route generation, cache population, weather refreshes, saved-summary regeneration
and job submission are not supervisor capabilities, even if a handler currently
uses `get_current_user` or an HTTP GET. Public endpoints retain their existing
anonymous contract; they must not expose private work.

Business writes must return `403` for the supervisor even for its own legacy
resources. No `user_id` switch, token impersonation, or global bypass in shared
ownership helpers is allowed. Tracking its own session and writing its audit
trail are intentional security writes, not edits to inspected business data.

## 3. Sessions, presence and JWT transition

Persist `auth_sessions` with a random UUID, user ID, creation/expiry timestamps,
`last_seen_at`, optional end timestamp and reason (`logout`, `password_changed`,
`identity_changed`, `role_changed`, `agency_changed`, `account_deleted`,
`operator_revoked`). Store the login-time agency context. Session identifiers
are not credentials; never persist bearer tokens or password/CAPTCHA material.

New JWTs contain `sub`, `sid`, `iat`, and `exp`. Expiry uses the existing
`auth.access_token_expire_minutes` setting, not a new implicit lifetime. There
are no refresh tokens or sliding expiry in this version. Each authenticated
request verifies the signature/expiry, session-to-user association, persisted
session expiry/revocation and current user/role in the database. A role claim
or process-local cache must not override current authorization.

- Login creates the session and `auth.login_succeeded` event atomically before
  returning a token. Only a credential-verified login has an authenticated actor.
- Logout revokes the calling session and records `auth.logout` atomically;
  other devices remain signed in. Reusing its token returns `401`.
- Password or email changes, operator role/agency changes and account deletion
  revoke all affected sessions, including the current one where applicable,
  in the same transaction. A successful self-update keeps its existing response
  shape; the frontend clears its token and returns to login after an email or
  password change. Name-only changes do not revoke sessions.
- Revocation applies to subsequent requests. It does not retroactively cancel
  an already accepted operation or running simulation. Administrative changes
  must serialize with session creation so a concurrent login cannot commit a
  session using a stale role or password after revocation.
- Update `last_seen_at` at most once per session per 60 seconds, using server
  time and a monotonic conditional update. No per-request activity event or
  browser heartbeat is required. Session validation failures caused by storage
  unavailability return `503`; they never authorize a request.
- A session is valid when not ended/revoked and `expires_at > now`. Expiry is
  derived even without a cleanup worker; it is not a logout event. An account
  is "active in the last 15 minutes" if it has a valid session whose
  `last_seen_at >= now - 15 minutes`. Logged-in but idle sessions are separate.
  Polling with a valid token counts as session activity, not proof of human
  interaction. Background calculation progress does not refresh user presence.

Browser closure cannot prove logout. Do not display "online", connected time,
or active working duration. Run duration is `completed_at - started_at` only
when both were recorded; do not substitute submission time for execution start.

At activation, signed legacy JWTs without `sid` return `401` and require a fresh
login. There is no grace period, automatic session reconstruction or invented
historical login. Frontend and backend must be deployed together for this
behavior. No token invalidation happens in this documentation commit. The
deployment plan must explicitly include this one-time sign-in requirement;
do not serve authentication traffic from a mixture of old and new backend
revisions, because old workers would accept tokens without checking revocation.
Provision supervisors only after all serving backend workers enforce the new
contract. Rolling back to an older backend removes server-side revocation
guarantees and requires an explicit token-invalidation plan.

## 4. Audit event contract

Persist append-only `audit_events`. Required logical fields are:

| Field | Contract |
| --- | --- |
| `id`, `schema_version` | Server UUID and integer version, initially `1` |
| `occurred_at`, `recorded_at` | UTC server event time and durable insertion time |
| `category`, `action`, `outcome` | `activity`/`security`; stable action below; `succeeded`/`failed`/`denied` |
| `actor_kind`, `actor_user_id`, `actor_role` | `user`/`anonymous`/`system`; verified user/role snapshot when present |
| `actor_agency_id`, `actor_agency_name` | Actor's agency snapshot; null for unverified/system actors and, under the accepted follow-up, a verified global supervisor |
| `owner_user_id`, `resource_agency_id`, `resource_agency_name` | Work owner and historical work agency when known |
| `resource_type`, `resource_id` | Typed target; null where the outcome has no verified target |
| `session_id`, `request_id`, `operation_id` | Optional session, server-generated request correlation and durable business/job correlation |
| `reason_code`, `metadata` | Allowlisted code and bounded, per-action versioned metadata |
| `deduplication_key` | Unique producer identity for retry-safe event persistence |

Keep snapshot UUIDs independent of live-row foreign keys so resource/user/agency
deletion cannot cascade-delete events or rewrite their actor/owner context. A
deleted user's name/email is not copied into events; display the retained UUID
as a deleted account. Resource and agency labels are bounded and safely rendered.
An event is not a complete snapshot of a deleted resource or its previous values.
Changed field names may be recorded; arbitrary old/new payloads may not.

Capture the work agency alongside newly created prediction runs, optimization
runs and annual analyses, server-side and immutable. Analyses inherit the source
work's recorded agency where available; do not relabel old work on owner transfer.
Reads expose `agency_context_source` as `recorded`, `derived_current`, or
`unknown`. Legacy agency information may be derived from current ownership and
GTFS links only when consistent, and must be labelled `derived_current`.
Conflicting evidence returns `unknown` plus an integrity warning; the supervisor
may inspect the saved record without silently repairing it. Filters and reports
must distinguish recorded agency attribution from a current derivation.

### Event catalogue

| Actions | Producer and metadata |
| --- | --- |
| `auth.login_succeeded`, `auth.logout` | Auth service; verified user/session and expiry |
| `auth.login_failed` | Login guard after incorrect credentials; anonymous actor, generic reason |
| `auth.captcha_rejected`, `auth.captcha_unavailable` | Turnstile boundary; endpoint/action and safe public reason |
| `auth.rate_limited` | Existing request limiter; endpoint and exhausted dimension, never raw identity |
| `auth.authorization_denied` | Authenticated permission boundary; route template and safe reason |
| `account.created`, `account.updated`, `account.deleted` | Account transaction; target ID and changed field names |
| `account.password_changed`, `account.role_changed`, `account.agency_changed` | Account/operator transaction; target and safe transition/reason; never password values |
| `auth.session_revoked` | Revocation transaction; affected session and reason; logout uses `auth.logout` instead |
| `work.created`, `work.updated`, `work.deleted` | Business transaction; resource type/ID, owner, agency, changed field names |
| `simulation.submitted` | Accepted request; operation ID and created run IDs/kinds |
| `simulation.started`, `simulation.completed`, `simulation.failed` | Run transition transaction; run ID/kind and safe error code where applicable |
| `supervision.detail_viewed` | Detail response boundary; target type/ID and section |

Login/logout/session-revocation events have category `activity`; authentication
rejections, CAPTCHA errors and authorization denials have category `security`.
Other catalogue actions have category `activity`. Successful registration/login
may include the boolean `captcha_verified` in their metadata, never a provider
token or raw verification response.

Work types cover bus model, bus, depot/custom location, vehicle block (including
sequential-planner edits), user-created auxiliary trip, annual analysis and saved
annual assumptions/results, and deletion/renaming of existing runs. Shared GTFS
edits use the same work actions with an agency and no private owner. Initial run
creation uses `simulation.submitted` rather than duplicate `work.created` events.
One accepted batch/Mean-Q95 request produces one submission event listing its
physical runs; each physical run has its own state-transition events. Failed
validation does not emit a submission or business-success event. System recovery
records interruption as `simulation.failed` with `actor_kind=system`, preserves
the original owner/work context and does not pretend the owner was logged in.

Anonymous failures never resolve an entered email into a verified user or agency.
Use domain-separated HMAC pseudonyms for normalized subject and trusted client IP
only when needed for correlation; follow the existing trusted-proxy boundary.
Use a dedicated secret shared across replicas, not the JWT signing secret, with
an explicit key version. Missing/invalid audit-key configuration fails startup
once the feature is enabled; rotation changes future pseudonyms without rewriting
events. Pseudonyms remain sensitive data. Do not expose them on ordinary user
responses or use them to attribute failed logins to named accounts.

No passwords/hashes, JWTs, CAPTCHA tokens, provider secrets, raw IPs, entered
email addresses, raw user agents, request/response bodies, SQL/stack traces,
arbitrary URLs/query strings, or unrestricted headers are stored in events.
Metadata is an allowlisted object capped at 8 KiB per event; large submissions
use counts plus `operation_id` and paginated linked runs instead of an unbounded
ID array. Set log redaction and output schemas explicitly; never serialize a
whole ORM user or arbitrary business JSON to create an audit payload.

### Durability, rejection and volume

Business mutation, immutable context and success event commit in the same SQL
transaction. Login session creation/success event and failure-state clearing
also commit together, while already-consumed rate-limit budgets remain durable
and independent. A failed audit insert rolls back the associated success and
returns `503`; no token or accepted job is returned. Do not rely on frontend
telemetry, best-effort HTTP middleware or in-memory background tasks for these
events. Job transitions and their events are atomic and retry-safe; lost event
storage must not leave a run falsely marked completed. Readiness exposes audit
storage/schema failures, and recovery must record its transitions too.

Rejection events use an independent bounded transaction after the rejection is
decided, so an HTTP exception cannot roll back an already-recorded failure.
Failure to record a rejection preserves its original `401`/`403`/`429`/`503`
and never grants access; emit a redacted operational error and degraded readiness
instead. A missing/expired session remains a `401`, not a named user's activity.
No additional credential lookup is allowed just to enrich rejected events.

To bound anonymous abuse, retain at most one security rejection per 60-second
bucket, `(action, endpoint, subject pseudonym, IP pseudonym)` plus an overall
per-replica cap of 60 anonymous rejection records/minute. Admission/sampling is
atomic across concurrent handlers on a replica and does not change existing
authentication budgets. These rejection counts are sampled observations, not
exact attempted-login totals. Authenticated success/business events are never
sampled. Audit health includes dropped/sampled security-event counters; the UI
labels security counts as a lower bound. Sampling state must itself be bounded.

Detail reads require a durable `supervision.detail_viewed` event before sending
private response data; if that insert fails, return `503`. Overview and list
pagination do not create recursive read events. Reading an event's detail emits
one event with that target ID, not one event per returned field or row. All
supervision responses use `Cache-Control: private, no-store` and must not expose
private file links that bypass authorization (including MinIO object URLs).

## 5. Retention and historical coverage

The following are engineering defaults for version 1, configurable with positive
durations and validated at startup; they are not a legal-compliance assertion.

| Data | Default retention |
| --- | --- |
| Activity, account and supervision-read events | 180 days from `occurred_at` |
| Security rejection events | 30 days from `occurred_at` |
| Ended/expired session rows | 30 days after the earlier of revocation/end or expiry |
| Existing authentication attempt counters | Existing short-window expiry and cleanup, unchanged |
| Business records and immutable work agency context | Existing business lifecycle; independent of audit retention |

Cleanup is a bounded, repeatable maintenance operation with its own database
privilege; no supervisor/agency-admin HTTP deletion or retention edit exists.
The application audit writer can insert/select but cannot update/delete events;
use a separate migration/maintenance identity and verify grants at installation.
Active sessions must never be removed by age-based cleanup. Cleanup must not
hold unbounded locks or delete business data. Application-user deletion revokes
sessions and preserves events until normal retention; exceptional erasure needs
an explicit operator procedure. Append-only application grants do not claim
tamper-proof storage against database administrators. Backup retention and restore
procedures must not silently reintroduce expired audit data into normal queries.

Persist an activation timestamp for the audit/session feature. Existing work is
readable with its real saved timestamps/status, but past access, duration,
parameter revisions or missing agency snapshots are never fabricated. Restoring
the database preserves activation history. APIs return coverage metadata so no
events before activation or outside retention is shown as "no activity".

## 6. Supervision API v1

All routes use `/api/v1/supervision`, bearer/session authentication and explicit
`supervisor` authorization. Existing ordinary API response shapes and ownership
filters are unchanged. The frontend uses these dedicated routes for inspection.

| Method and suffix | Response/purpose |
| --- | --- |
| `GET /overview` | Distinct active users, logins, physical runs by kind/status, agency distribution, coverage |
| `GET /agencies` | Paginated agency identities and current user counts. Saved-work totals are available in the overview for one selected agency. |
| `GET /users` | Current identity, affiliation, role, last successful login, last seen and valid-session count |
| `GET /users/{user_id}` | User summary; links/filters for sessions, events and saved work |
| `GET /sessions` | Paginated session summaries, optionally filtered by user; no tokens or pseudonyms |
| `GET /events` | Paginated chronological register; includes deleted-resource references |
| `GET /events/{event_id}` | One sanitized audit event, including allowlisted metadata |
| `GET /runs` | Prediction/optimization summaries with kind, owner, work agency, saved parameters/status/timestamps |
| `GET /runs/{kind}/{run_id}` | Saved run inputs, available results and linked-resource references |
| `GET /analyses` | Annual-analysis summaries, owner/agency context and saved-result availability |
| `GET /analyses/{analysis_id}` | Saved analysis configuration, assumptions/results and linked run references |
| `GET /resources/{kind}` | Paginated supporting private/shared resources |
| `GET /resources/{kind}/{resource_id}` | Saved supporting-resource detail and references |

Run `kind` is `prediction` or `optimization`. Resource `kind` is `bus-models`,
`buses`, `depots`, `shifts`, `auxiliary-trips`, or `gtfs-routes`; arbitrary table
names are rejected. A depot/custom-location uses `depots`; block programme data
is returned with `shifts`. Source GTFS trip/stop references required to understand
a saved block are returned through its detail with the same authorization.

Overview accepts `from`, `to` and `agency_id`. When filtered by agency, active
users use current affiliation, logins use the login-time agency, and saved work
uses its stated work-agency attribution. These bases must be visible in the UI.
Overview fields are explicitly named: `active_users_last_15_minutes` is a current
distinct-user count independent of the selected historical window; `login_successes`
uses recorded login events; `prediction_runs` and `optimization_runs` count
physical persisted records by creation time, not logical user submissions or
events. The status breakdown is current saved status for those records.
`simulation_submissions` counts retained submission events and has separate
coverage. Never add physical runs to submissions or label their sum
"simulations performed". Deleted work contributes to retained activity but not
current-record totals. Active users are distinct user IDs, not session counts.

### Filters, pagination and response shapes

- `from`/`to` are RFC 3339 instants with a timezone, interpreted as `[from, to)`.
  For overview/events, omitted values mean the last 30 days ending at server
  `now`; windows over 366 days or `from >= to` return `422`. Other lists include
  all saved records by default and accept the same bounded window explicitly.
  Users filter their creation timestamp, sessions their login time,
  runs/analyses their creation time, events their occurrence time. Supporting
  resources without creation timestamps reject date filters with `422`. Agency
  rows have no creation timestamp, so their list also rejects date filters;
  no GTFS or user date is substituted.
- Applicable filters are `user_id` (owner/target user), `actor_user_id` (events
  only), `agency_id` (work agency, event resource agency or session login agency;
  current affiliation for users), `actor_agency_id` (events only),
  `agency_context_source` (work lists), `kind`, `status` (runs/sessions),
  `category`, `action`, `resource_type`, `resource_id`, `operation_id` (events).
  Session status is `valid`, `revoked` or `expired`; revoked takes precedence.
  All supplied filters intersect. Unknown/inapplicable filters, kinds, statuses,
  actions and malformed UUIDs return `422`, never silently broaden a query.
  `user_id` on events matches `owner_user_id`; account events set that target,
  login events set the verified user, anonymous failures set neither.
- `q` is an optional literal case-insensitive identity/name search (max 100
  characters) on user/agency lists; escape SQL wildcard characters. It never
  searches secrets or anonymous attempted identities.
- Use existing [paginated response conventions](../app/schemas/pagination.py):
  `items`, `total`, `skip`, `limit`, `count`, `has_next`, `has_previous`;
  `skip >= 0`, `limit` is one of `20`, `50`, `100` (default `20`).
  Default sorting is timestamp descending then UUID descending; resources
  without timestamps sort by UUID descending. Ties are deterministic. Counts
  and items use the same filters/database snapshot within a response; pages
  are live views, so inserts/deletes can move rows between requests.
- Every supervision response adds `meta` with `schema_version`, `generated_at`,
  `audit_enabled_at`, `activity_retained_from`, `security_retained_from`,
  `sessions_retained_from`, `security_counts_are_sampled`, and
  `coverage_complete_for_requested_window`. A `coverage` object additionally
  reports the available interval and completeness for each returned metric
  (`logins`, `security_rejections`, `submissions`, `sessions`, `saved_work`);
  the aggregate flag is true only when all applicable sources cover the window.
  Current saved-work counts describe current records, not deleted history.
  Business records have separate coverage from audit events; a deleted business
  result cannot be recovered from an event. A list with no matches is `200`
  with `items: []` and `total: 0`.
- Detail payloads are versioned typed DTOs with `read_only: true`, identity,
  owner/agency context, timestamps, saved inputs/results and authorized related
  references. Missing persisted results are `null` with
  `availability: not_computed|unavailable`; they never trigger computation,
  weather/model downloads, cache repair, ownership repair or job scheduling.
  Related deleted resources have `available: false`; their detail returns `404`.
  No arbitrary client field selects a user/tenant execution context.

Errors: `401` missing/invalid/expired/revoked/legacy token; `403` valid ordinary
role or forbidden supervisor action; `404` absent target; `422` invalid filters;
`503` authentication/audit storage unavailable. Standardize new supervision
errors as `{"detail":{"code":"...","message":"..."}}` with codes
`supervision_forbidden`, `supervision_not_found`, `supervision_unavailable` as
applicable; validation retains FastAPI's normal `422` shape. Existing auth/CAPTCHA
errors keep their existing public codes and avoid account-existence disclosure.

## 7. Implementation acceptance and release boundary

Each implementation step adds its relevant permanent regression tests. Before
the combined release, verify:

1. Role matrix over all routes, including GET side effects, POST calculations,
   direct API calls, guessed foreign IDs, manipulated owner/agency fields and
   attempted supervisor promotion/reset/demotion by agency admins. Ordinary
   ownership restrictions remain intact; cross-agency supervisor reads work.
2. Real PostgreSQL migration/init parity, indexes, audit grants, non-cascading
   history, immutable agency context and bounded retention cleanup. Do not
   regenerate models/schemas destructively or apply migrations to deployments
   as part of specification work.
3. Session creation, concurrent logins/revocation, independent devices, expiry,
   replay after logout, password/email/role/agency changes, legacy JWT rejection,
   presence boundaries and server-clock consistency. No session is reconstructed
   from an invalid token; database failures deny access.
4. Atomic account/work/run events, rollback on event failure, committed anonymous
   rejections, retry deduplication, bounded sampling under concurrency, async run
   transitions and restart recovery. Secret-canary tests verify event, API and
   operational-log redaction. No fabricated success or named failed-login actor.
5. Read-only details with no computation/download/job or business write, even
   with missing results. Audit failure prevents private detail delivery. Existing
   and deleted resources, mixed/unknown historical ownership and agency context,
   filtered totals, deterministic pagination and retention coverage are tested.
6. Frontend access/navigation, all supported languages, empty/error/loading
   states, user history, filtered overview, linked saved work, session expiry
   and the post-credential-change login flow. Supervisor details expose no edit,
   delete or recalculate action; backend enforcement is tested independently.
7. CAPTCHA registration, ordinary/conditional login, quotas, provider failures,
   timeout and concurrent failure reset continue to pass. Browser tests provide
   the global deterministic `/api/v1/version` mock where no backend is started;
   investigate all other proxy failures and unmocked API calls.

Step 1 changes documentation only and needs link/format/contract review, not
application test execution. Later steps run targeted tests as well as the
appropriate full backend/frontend suites and production build, respecting the
eight-CPU local test budget. Release version selection, tagging, publishing,
staging and production deployment remain later, separate operations. Neither
this contract nor a local passing suite authorizes deployment.
