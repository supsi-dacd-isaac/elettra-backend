# Session-bound authentication and security activity (step 4)

The [password recovery contract](password-recovery-contract.md) specifies the
planned public email-link recovery flow, including transactional password
replacement and revocation through the existing session machinery. That
follow-up now has [SQL/ORM storage foundations](password-recovery-storage.md);
the public recovery endpoints are not yet implemented. `/auth/me/password`
still requires the current password.

The [global-supervisor authentication follow-up](global-supervisor-auth.md) now
implements null-agency supervisor login, profile, session and audit handling on
storage 016. Existing ordinary/legacy sessions retain their agency snapshots.
Operator conversion, complete monitoring presentation, frontend and local cutover
remain pending; this does not repeat the original JWT activation procedure.

This implements the session/account portion of the
[supervision contract](supervision-contract.md). Step 5 now adds
[work and simulation events](work-audit.md), and step 6 adds
[global supervision APIs](supervision-api.md). The frontend remains pending.
Existing CAPTCHA actions, error codes,
failure thresholds and request budgets are preserved.

## Login and token validity

The login failure window owns one PostgreSQL transaction. Credential lookup
locks the matching user row before verifying the password. On success the same
transaction clears login failures, creates `auth_sessions`, records
`auth.login_succeeded`, and commits before returning a token. Rate-limit budgets
have already committed independently and are not reset by login success or an
audit failure. User-row locking serializes login with password/email/admin-role
changes and operator promotion/demotion. A failed session/event insert rolls
back the successful login work, including failure clearing; no token is returned.

JWTs contain `sub`, `sid`, `iat`, `exp`, with times derived from the database
clock and the configured `auth.access_token_expire_minutes` (positive integer).
Expiry is absolute and unchanged by activity. There are no refresh tokens.
Clients still receive `{"access_token":"...","token_type":"bearer"}`.
Tokens themselves are never stored in the database or audit metadata.

Each authenticated request checks the signature/expiry, live user/current role,
session ownership, persisted expiry and revocation. A token cannot extend its
session lifetime or claim an issued-at time before session creation. After the
one-way activation, legacy tokens without `sid` require a new login. A missing or
invalid session returns `401`; unavailable authentication storage returns `503`.
Anonymous invalid tokens are not attributed to a named account.

`last_seen_at` advances using a conditional database update at most once per
60 seconds per session. A successful update commits before business handlers,
so read-only requests also persist activity. Its write never extends expiry.
This is authenticated-request activity, including permission-denied requests
and browser polling, not measured human working time. Background calculations
do not update it. Future UI presence uses "active in the last 15 minutes",
not "online" or connected duration.

## Ending sessions and account events

| Operation | Sessions ended | Durable activity |
| --- | --- | --- |
| Explicit logout | Calling session only | `auth.logout` |
| Own/admin password change | All not-yet-ended sessions, including caller where applicable | `account.password_changed`, `auth.session_revoked` |
| Own/admin email change | All not-yet-ended sessions | `account.updated`, `auth.session_revoked` |
| Agency-admin ordinary-role change | All not-yet-ended target sessions | `account.role_changed`, `account.updated`, `auth.session_revoked` |
| Operator supervisor transition | All not-yet-ended target sessions | Existing transactional operator events |
| Account deletion | All not-yet-ended sessions | `account.deleted`, `auth.session_revoked` |
| Name-only change | None | `account.updated` with changed field names |
| Natural expiry/browser closure | No fabricated logout | Expiry is derived; closure is not observable |

Revocation and account changes/events share a transaction. An account operation
that fails, including deletion blocked by references, cannot leave a successful
event or committed revocation behind. Already-ended sessions are never rewritten.
Expiry is not an activity event. Requests accepted before a concurrent change
may complete; new requests cannot reuse revoked tokens.

The administrator is the actor when editing another account; the target is the
owner/resource. Public registration records an anonymous actor and the newly
created target, without inventing an authenticated session. Agency identities
are server-side snapshots. Changed names/emails, password values/hashes, arbitrary
request bodies and provider responses are not copied into account-event metadata.
After a successful email/password change, clients must clear their old token
and sign in again; existing success response shapes are preserved.

## Rejection events and pseudonyms

`auth.login_failed`, `auth.captcha_rejected`, `auth.captcha_unavailable`,
`auth.rate_limited`, and verified `auth.authorization_denied` events are written
through an independent bounded transaction after the rejection is decided.
Incorrect passwords commit their failure-window count first. Provider problems
do not count as incorrect passwords. A failure to record a rejected request
preserves the original `401`/`403`/`429`/`503` and never grants access.

Anonymous entered identities stay anonymous even if an account with that email
exists. Correlation uses domain-separated HMAC-SHA256 for the normalized subject
and the existing trusted-proxy client-IP boundary. No plaintext attempted email,
IP, user agent, JWT, password or CAPTCHA token enters the event. The event stores
a key version and safe endpoint/reason metadata. Audit request IDs are generated
server-side; a caller cannot choose the deduplication identity.

Shared PostgreSQL sampling permits at most one anonymous rejection per
action/endpoint/subject/IP in a rolling 60-second window, and at most 60 per
replica in that window. The global budget is checked first, bounding attacker
identity-cardinality growth. Already-sampled attempts can consume that budget;
security counts are therefore lower-bound observations, not exact totals.
Sampling uses separate HMAC namespaces/key material and never alters login or
CAPTCHA budgets. Authenticated denials and successful business/account events
are not sampled. Default replica identity is the container hostname; workers in
one replica must share `AUDIT_REPLICA_ID` if their hostnames differ.

Sampling/storage has a bounded deadline. A redacted operational error and audit
health flag report storage failure; private driver details and input values are
not logged. Readiness exposes audit failure observations and sampled-rejection
counters, and fails when audit configuration/storage is not ready. A later
successful durable write clears the local storage-failure flag. The failure
counter is diagnostic, not a count of user login attempts.

## Required configuration

Startup and readiness also require the persisted activation timestamp. They
never create it or change configuration automatically; use the operator cutover
procedure below before starting this revision.

Supply a dedicated secret and version to every backend replica, separately from
the JWT signing secret. Missing, empty, short/placeholder keys and key reuse fail
startup; debug/test mode does not create a production bypass.

| Variable | Meaning |
| --- | --- |
| `AUDIT_HASH_KEY` | Non-placeholder secret of at least 32 characters, different from `APP_SECRET_KEY` |
| `AUDIT_HASH_KEY_VERSION` | Required 1–32 character identifier (`A–Z`, `a–z`, digits, `_`, `-`) |
| `AUDIT_REPLICA_ID` | Optional shared replica identifier; defaults to hostname |
| `AUDIT_STORAGE_TIMEOUT_SECONDS` | Optional rejection-storage deadline, greater than 0 and at most 5 seconds; default 2 |

The equivalent YAML section is `security_audit`, with fields `hash_key`,
`hash_key_version`, `replica_id`, `storage_timeout_seconds`. Environment overrides
are validated rather than silently discarded. Dotenv audit keys are consumed
into typed secret fields rather than left as plaintext settings extras. The key
is excluded from model dumps/repr. Rotate by supplying a new key/version and
restarting replicas; old event pseudonyms are not rewritten. Keep database
writer and migration/maintenance credentials separate as required by migration 013.

## Later coordinated deployment and activation

This implementation does not change a running deployment or activate its database.
During the combined release, after backup, migrations and restricted runtime
credentials are ready:

1. Configure both the JWT and dedicated audit keys, plus the existing CAPTCHA
   provider credentials/hostnames. Prepare the compatible frontend/backend.
2. Stop serving traffic from old backend revisions. Do not mix revisions that
   ignore session revocation with the new ones.
3. With `SUPERVISION_OPERATOR_DATABASE_URL` set securely, run
   `python -m scripts.activate_session_auth`. This checks operator ownership and
   schema, then sets `supervision_state.activated_at` once. Repeating it returns
   the original timestamp. It does not create accounts, issue tokens, grant
   database memberships, or fall back to application credentials.
4. Start the new backend, verify readiness and real login/logout, then make the
   compatible frontend available. Existing users need to sign in again.
5. The [supervisor operator command](supervisor-permissions.md) can now assign
   supervisors. Global inspection pages/APIs still require their later steps.

The activation command has the same sanitized failure/acknowledgement behavior
as supervisor provisioning. After an unacknowledged commit, inspect stored state
before retrying. Do not reset activation for rollback: an older backend ignores
revocation and requires an explicit token-invalidation rollback plan.

## Verification

`bash scripts/test_supervision_schema.sh --sessions` runs the fixed schema,
authorization and session/audit regressions on a disposable PostgreSQL instance.
Set `SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine` to repeat on the CI major
version. `bash scripts/test_auth_counters.sh` remains the independent CAPTCHA
regression runner. No test runner migrates or activates an application database.

Local validation on 2026-11-27:

- 288 schema/authorization/session/audit tests passed on disposable PostgreSQL 18.
- The complete backend suite passed 1785 tests on disposable PostgreSQL 16;
  79 optional dataset/provider integration cases were skipped. This included the
  session/audit SQL cases with real dependency factories and restricted runtime
  credentials. The test container shared only its disposable database's isolated
  network namespace; it had no access to the host's running database/services.
- The independent CAPTCHA/counter runner passed 239 tests.
- A single-connection-pool regression verified that concurrent forbidden
  requests release their authentication transaction before writing denial events.
- Existing planner/GTFS fixtures now seed real bound sessions. Two cached-weather
  metadata-shape tests use deterministic cached-series fixtures and assert no
  upstream fetch; weather-generation logic was not changed.

The full check used the existing cached Python application image with this
checkout and its test libraries mounted, at most eight logical CPUs, and no
published database ports. No application image was published, deployment was
changed, or real account/activation state was modified. Full frontend/browser,
live provider and deployment checks remain later release work.
