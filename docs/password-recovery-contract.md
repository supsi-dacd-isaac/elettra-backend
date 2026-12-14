# Password recovery contract (step 1)

Workspace transition note (2026-12-11): this page records the existing recovery
design and its own historical step sequence. The
[personal workspace/account contract](personal-workspaces-contract.md) defines
the new combined plan; its step 13 adapts recovery's existing company/generation
bindings. Changing an active personal workspace must not invalidate a reset
proof, change credentials, revive stale authority or move existing work. No
recovery code or schema is changed by this documentation-only step.

Status: implemented on paired backend/frontend branches `codex/password-recovery`.
The [SQL foundations](password-recovery-storage.md), [mail service](password-recovery-mail.md),
public APIs, audit, request/reset UI and permanent regression tests are present.
[Verification](password-recovery-tests.md) and the [rollout guide](password-recovery-rollout.md)
cover isolated tests and later activation. The existing application database and
running deployment have not been migrated or enabled. Push/release remain later
operations.

## User journey and account boundaries

The current login offers administrator contact; changing a password through
`PUT /auth/me/password` requires the current password. Add this self-service
journey alongside those existing operations:

1. Choose **Password dimenticata?** at login, enter the account email and complete
   Turnstile. The request does not ask for an agency or an authenticated session.
2. Show **Se l'indirizzo è registrato, riceverai un'email con le istruzioni.**
   This acknowledges a request, not mailbox delivery or account existence.
3. Open the email link, valid for **15 minutes from request acceptance**.
4. Enter the new password twice and submit. Opening the link alone changes
   nothing, including when a mail-security scanner opens it.
5. On success, show a completion screen and offer normal login. Send a separate
   change notification. Revoke the recovered account's existing sessions and
   invalidate its other pending recovery requests and links.

Apply this journey to `admin`, `analyst`, `viewer` and `supervisor`, including
the global supervisor with `company_id = NULL`. Mailbox access authorizes only
replacement of that account's password. Its ID, role, agency, owned resources
and historical records remain the same. Recovery never creates a replacement
user, promotes a role, assigns an agency or grants operational permissions.
An account without access to its mailbox needs operator-assisted identity
verification outside this self-service flow; an anonymous requester cannot
select a different delivery address.

Requesting a link must not change the password, revoke sessions, lock the
account, consume login-failure quotas, or invalidate previously issued links.
Only successful password replacement or a subsequent credential/authorization
change makes outstanding links unusable. This prevents unsolicited requests
from continually breaking a legitimate user's recovery email.

## Public API

Both operations are public and independent of bearer authentication. Their
clients must not attach the currently logged-in account's Authorization header.
Bodies forbid extra fields, especially user/agency IDs, role, recipient,
callback URL or a client-selected sender. Responses use `Cache-Control: no-store`.
Passwords, CAPTCHA tokens and reset tokens are secret fields: neither public
validation errors nor model dumps/repr may echo submitted values.

### Request a link

`POST /auth/password-reset/request`

```json
{
  "email": "user@example.invalid",
  "captcha_token": "<Turnstile token>",
  "language": "it"
}
```

- Email is syntactically validated, length-bounded and normalized with the
  existing strip/casefold account convention. Language is `en`, `it`, `fr` or
  `de`, defaults to `en`, and controls email templates only.
- Require server-verified Turnstile with action `password_reset_request` and
  the existing local/staging/production hostname and key rules. CAPTCHA
  failure does not trigger an account lookup or a delivery attempt.
- Enforce shared PostgreSQL quotas before enqueueing; do not use replica-local
  counters or the login incorrect-password window for recovery.
- For a valid, permitted request, query the account using the same bounded
  lookup path, prepare the same padded encrypted job shape for found/not-found
  cases, and commit a delivery job before acknowledging it. A missing or
  ambiguous legacy email match is not an error exposed to the requester.
- Account resolution, job insertion and response handling must not branch into
  SMTP work for known addresses or a fast HTTP exit for unknown ones. No SMTP,
  password hashing or breach-provider call belongs in this request path.
- The queued job binds the request to the account ID and credential state at
  acceptance, when there is exactly one matching account. It must not resolve
  later to a newly created user that happens to reuse the same email.

Return the identical **202** body for registered and unregistered addresses:

```json
{
  "status": "accepted",
  "message": "If the address is registered, you will receive an email with instructions."
}
```

An accepted request means its encrypted job is durable. Provider problems after
acceptance never change that HTTP result or become publicly queryable by job ID.
There is no account-existence probe or delivery-status endpoint.

### Set a new password

`POST /auth/password-reset/confirm`

```json
{
  "token": "<single-use reset token>",
  "new_password": "<new password>",
  "confirm_password": "<same new password>",
  "language": "it"
}
```

The optional bounded language (en/it/fr/de, default en) selects only the
completion-notification language, never the account.

The token alone selects the account; do not accept an email or user ID here.
Require matching passwords, reuse the existing strength validation, bounded
breach check and `get_password_hash` implementation. Preserve the current
breach-service availability policy. Do not trim or normalize passwords. New
reset passwords must fit the configured bcrypt representation (at most 72
UTF-8 bytes), rather than being silently truncated; verification of existing
password hashes remains compatible.

Return **200** only after the account transaction commits:

```json
{
  "status": "completed",
  "message": "Password reset completed. Sign in with your new password."
}
```

Do not return a JWT, reset token, account ID, email or role. Confirmation does
not automatically log in or create an authenticated session. No CAPTCHA is
required on confirmation: the high-entropy token and independent quotas protect
this operation. An invalid token must not invoke expensive password hashing or
the external breach check.

### Errors and abuse limits

Use the existing `detail` envelope and sanitized public messages. Structured
errors carry `detail.code`/`detail.message`; retain existing CAPTCHA codes and
the existing 429 `Retry-After` contract.

| HTTP | Meaning |
| --- | --- |
| 400 `password_reset_invalid` | Malformed, unknown, expired, used or invalidated token; deleted or changed account. Same message for all these cases. |
| 403 existing CAPTCHA code | Request challenge missing, invalid or rejected; no account-specific details. |
| 422 `password_reset_validation` | Invalid body, language, email syntax, password policy or confirmation mismatch. Safe field/reason codes only, never input values. |
| 429 | Request or confirmation quota exceeded; bounded retry information, independent of account existence. |
| 503 `password_reset_unavailable` | Disabled/unready feature, unavailable quota/storage, or an account transaction that could not complete. |
| 503 `captcha_unavailable` | Request challenge provider unavailable, following existing CAPTCHA behavior. |

Initial shared limits, with validated positive configuration and separate
namespaces from login/registration:

| Operation | IP | Subject | IP/subject pair | Additional shared budget |
| --- | --- | --- | --- | --- |
| Request | 20/hour | 3/hour and 1/minute per normalized email | 3/hour | 300/hour across replicas |
| Confirm | 30/15 minutes | 5/15 minutes per presented token | 5/15 minutes | 1000/15 minutes across replicas |

Hash subjects using domain-separated keyed counters; never persist plaintext
attempted emails, tokens or IP addresses in quota keys. Known/unknown subjects
consume the same budgets. Use the current trusted-proxy client-address boundary.
Limit request bodies to 16 KiB before secret-bearing validation and bound token
and CAPTCHA lengths. Independent quotas remain consumed if later work fails.
Do not reset existing login failures or other authentication quotas on recovery.

## Token storage, binding and transactions

Generate 32 random bytes using the platform cryptographic generator and encode
as unpadded base64url (43 characters). Reset tokens are opaque, distinct from
login JWTs and unusable for any other endpoint. The token table stores a unique
SHA-256 digest, never the raw token or a duplicate password hash.

Use database time for acceptance, absolute expiry, consumption and invalidation.
Expiry is `accepted_at + 900 seconds`; retries, page loads and worker restarts
never extend it. Several permitted requests may coexist; one successful reset
invalidates all other requests/links for that account.

Bind each request and token to its immutable user ID and a versioned,
domain-separated HMAC of the current normalized email, password hash, role and
agency ID (including explicit null). Use a dedicated recovery binding secret,
separate from JWT, audit and mail-encryption keys. Do not expose the binding or
its inputs in responses or audit events.

Recheck this binding when preparing/sending a link and when consuming it. Own
or administrative password/email changes, supervisor promotion/demotion and
agency changes therefore invalidate older requests even if a cleanup job has
not run. Name-only changes do not invalidate them. User deletion/recreation
cannot resurrect a link. Explicit invalidation hooks should also cancel pending
jobs/links under the existing user-row lock; the binding is the fail-safe.

Confirmation has one account transaction:

1. Locate the token candidate by digest without granting any authority yet.
   Acquire the existing user-row lock, then lock and recheck the token, current
   binding, unused state and unexpired lifetime. Keep this user-first lock order
   consistent with login and account changes. A worker must acquire/commit a
   bounded job lease before taking an account lock, not invert that order.
2. Validate the new password with bounded provider calls; do not keep an
   unbounded network operation inside a database transaction. Recheck expiry
   after validation and before applying any changes.
3. Replace only this user's password hash; consume this token and invalidate
   sibling tokens and pending reset-link jobs. Revoke not-yet-ended sessions
   using `revoke_sessions(..., reason='password_changed')`.
4. Append the successful account/revocation audit events and a durable password
   change notification job, then commit. There is no SMTP call in this transaction.

Any account/audit/outbox failure rolls back all of those effects. A validation
failure does not spend the token. Two simultaneous confirmations permit at
most one success; the loser gets the generic invalid-link error. Existing login
serialization ensures a login before reset is revoked and a login after reset
must verify the replacement password. Previously accepted simulations continue;
revoking access must not cancel or recompute saved/running work.

A lost HTTP acknowledgement after commit is not rolled back or retried as a new
reset. The consumed link will be invalid on replay; the completion email and a
normal login with the chosen password resolve that case.

## Persistent email delivery and local development

The API and notification worker use a PostgreSQL outbox, not an in-process
background task as the sole delivery mechanism. Queue both known and unknown
request shapes, but silently discard jobs without an eligible bound account.
Never send to an address merely supplied as a callback or alternate recipient.

The worker prepares the token and encrypted email payload in a committed
transaction before contacting SMTP. Persist a recoverable copy of the link
**only in authenticated-encrypted outbox payloads**, with a fresh nonce and
job-ID/purpose authenticated context; the reset-token table still contains only
the digest. Recipient, language and request-time binding are protected in the
same envelope. Keep versioned encryption keys outside PostgreSQL, Git and logs,
separate from the binding/JWT/audit secrets. Use the existing cryptography
dependency with an authenticated encryption primitive, not custom encryption.

SMTP retries reuse that prepared token, its original expiry and a stable
Message-ID. Do not generate a fresh link on every retry. Recheck expiry,
invalidation and account binding before attempts. Outbox leases must be bounded
and recover after process failure. Fence claims with a lease identifier: token
preparation and state updates require the current lease, so a stale worker
cannot replace an already-prepared token. A lease must outlast the bounded SMTP
attempt deadline. SMTP delivery is at-least-once: a lost server
acknowledgement can cause a duplicate email; it cannot allow a second reset.

Use at most three SMTP attempts per job, with retries no earlier than 30 and
120 seconds after the preceding failure, and an overall 15-second attempt
deadline. Skip an attempt when its link is already expired. Permanent recipient
or authentication errors stop that job and record a sanitized operational
failure; never return provider diagnostics to the original requester. An SMTP
acceptance does not prove arrival in the inbox. After a successful password
transaction, notification failure never restores the old password or sessions.

Clear encrypted payloads once jobs are sent, discarded, permanently failed or
expired. Retain only non-secret operational status for at most 24 hours; purge
expired/consumed token records within 24 hours after they become unusable.
Cleanup is bounded and affects only recovery tables. Already-issued tokens and
queued payloads need their key versions until expiry/cleanup; an unavailable
key makes the affected job/link fail closed and must be visible operationally.

| Environment | Delivery contract |
| --- | --- |
| Local development | Explicit Mailpit transport; SMTP stays inside the local stack, mailbox UI binds to loopback, and external relaying is disabled. No SUPSI account or credentials are required. Use `elettra@supsi.ch` as a simulated From address only. |
| Staging/production | Approved SUPSI SMTP service, certificate-verified TLS and authorized `elettra@supsi.ch` sender. Relay/OAuth2/credential requirements come from SUPSI ICT; do not assume that creating a mailbox enables basic SMTP authentication. |

Email templates have text and HTML variants in the four supported languages.
The recovery email includes the link, its absolute expiry and instructions for
an unsolicited request. The confirmation email contains no password or recovery
token. Mailpit is the intended observable mailbox for local end-to-end tests;
those tests must never send real institutional mail.

## Link handling and frontend routing

Build links from an explicit environment-owned public frontend base URL,
including the `/elettra/` path. Never trust request `Host`, forwarded host,
`Origin`, arbitrary redirect parameters or a user-submitted callback URL.
Production requires HTTPS. Staging defaults to HTTPS and can explicitly allow
one HTTP base URL for testing. Development permits loopback HTTP.
The SPA entry is `#reset-password?token=<secret>`; the token is inside the URL
fragment, not an HTTP query/path that reverse-proxy access logs receive.

Introduce public `forgot-password` and `reset-password` routes separately from
guest-only login/register routes. They must work for anonymous users, global
supervisors, an expired stored JWT, temporarily unavailable `/auth/me`, and a
browser currently signed into another account. Opening them grants no protected
workspace access and performs no automatic confirmation request.

Capture the token into page-scoped memory and scrub it with `history.replaceState`
before generic navigation/history state, error reporting or third-party widgets
can retain it. Use `Referrer-Policy: no-referrer` and no-store recovery responses.
Never copy the token into local/session storage, IndexedDB, route-state objects,
analytics, screenshots of filled fields, logs, or persisted form drafts. It is
sent only in the explicit confirmation POST body. Leaving the page clears it;
refresh after scrubbing offers reopening the email link or requesting another.

Use the established loading popup, prevent duplicate form submissions, retain
safe email/language drafts on recoverable request failures, and request a fresh
CAPTCHA token for another request attempt. Keep password/token fields out of
persisted drafts and error messages. Translate success, invalid-link, quota,
provider/storage failure and password-validation states; fit 320px viewports.

After success, offer ordinary login without implicitly authenticating anyone.
If a browser credential is present, revalidate that captured credential through
the existing session mechanism: a revoked credential is cleared, a still-valid
other account is retained, and a late response cannot clear a newer login. Do
not silently log out an unrelated account. A public completion screen can offer
explicit account switching; protected route checks and role-based destinations
remain authoritative.

## Monitoring and operational visibility

Extend the finite audit vocabulary, database constraints, writer allowlists,
metadata sanitizers and frontend filters/translations together. Preserve
existing events and retain their current visibility/retention semantics.

- Add `auth.password_reset_requested` and `auth.password_reset_rejected` as
  sampled anonymous security observations, correlated only with the existing
  HMAC subject/IP scheme. A known email does not turn an anonymous request into
  a named login or reveal a target identity. CAPTCHA and quota rejections keep
  their existing action names with recovery endpoint labels.
- A successful reset appends the existing `account.password_changed` event
  with an allowlisted `method: 'password_recovery'`, plus the usual
  `auth.session_revoked` events. The actor remains anonymous: mailbox-token
  possession is not an authenticated user session. The recovered user is the
  owner/resource with server-resolved agency context, including global scope.
  Extend the revocation helper to carry that anonymous audit context while
  preserving the actual user/admin actor for existing authenticated callers.
- Record mail queue age, attempt counts, sanitized failure categories and worker
  readiness as operational diagnostics. No mailbox contents, link, digest,
  binding, credential value, attempted email, IP or SMTP response enters audit
  metadata, metrics labels, public readiness details or supervision payloads.

Successful reset/audit events are transactional and unsampled. Sampled request
events remain lower-bound security observations. Never equate requested links,
SMTP acceptance or failed confirmation attempts with successful authentication.
Failed anonymous security-event storage preserves the original public rejection;
it cannot grant recovery or undo a committed rate limit. A committed queue
request must not be reported as rejected merely because an independent sampled
observation failed; expose that failure through existing audit health instead.

## Additive storage, configuration and preservation

Step 2 introduces migration `017_password_recovery.sql`, subject to checking
the migration sequence again at implementation time:

- `password_reset_tokens`: internal ID, existing user ID, unique token digest,
  credential binding/key version, acceptance/expiry and consumption/invalidation
  timestamps. No raw token, plaintext email, password or duplicate password hash.
- `password_recovery_jobs`: internal ID, constrained purpose/state, versioned
  encrypted payload, attempt scheduling, lease and lifecycle timestamps. No
  publicly readable job identifier or new supervision detail endpoint.
- New-table indexes/checks and least-privilege API/worker/cleanup grants. A
  foreign key from a new token table may remove only recovery rows when its
  user is deleted; do not add cascades to existing audit or business tables.
- Expand the audit vocabulary/checks and exact schema-catalog validation
  coherently, without resetting `supervision_state`, activation/history floors,
  or immutable event/session/resource snapshots.

Do not rewrite existing users, credential hashes, sessions or business/history
rows when applying the migration. Existing IDs, roles, null-agency supervisors,
simulations, results, fleet, GTFS, ownership and agency provenance are preserved.
Account creation is not part of recovery. Only a later successful reset updates
its target's password, session termination state and new recovery rows, while
appending the intended audit/notification records.

Introduce typed `password_recovery` and `mail` settings with an explicit enabled
flag, environment mode, public base URL, sender, secret key versions, limits,
SMTP TLS/authentication settings and bounded worker configuration. Disabled
recovery must not require mail credentials or prevent existing login/monitoring;
its public recovery endpoints return the same unavailable response. Enabling it
requires validated storage/grants, keys and the selected transport. A Mailpit
configuration, test bypass or plaintext remote SMTP is rejected in non-local
mode. Supply frontend runtime availability coherently with the backend; hiding
a link alone is not authorization or a substitute for backend validation.

With recovery disabled, the compatible new binary must accept either the exact
pre-recovery migration-016 catalogue or the exact migration-017 catalogue.
Validate those two known shapes explicitly rather than accepting arbitrary
constraint drift. With recovery enabled, require the complete migration-017
shape and grants. Test both disabled configurations as backward-compatibility
cases; do not force a migration merely to keep existing authentication working.

The later rollout must account for exact supervision schema checks in existing
backend versions: expanding a vocabulary is data-preserving, but does not imply
that an old binary will accept a changed catalogue. Use a coordinated compatible
backend/frontend/worker deployment, not mixed incompatible revisions. Do not
run migrations, start Mailpit/workers, change a real user's password, replace
containers, push or release as part of this documentation step.

The public `GET /auth/password-reset/config` exposes only an enabled boolean;
it carries no account, transport or queue information and uses no-store headers.

## Acceptance checks and implementation commits

Implementation sequence and verification responsibilities:

| Step | Repository | Deliverable |
| --- | --- | --- |
| 1 | Backend | This contract and documentation links; no runtime/storage changes. |
| 2 | Backend/DB | Additive recovery/outbox migration, ORM definitions, compatible catalog/grant checks and migration preservation tests. |
| 3 | Backend | Typed mail/key configuration, persistent worker, encryption, bounded SMTP retries, multilingual templates and a documented local Mailpit setup. |
| 4 | Backend | Public request API, CAPTCHA action, shared quotas, uniform responses and durable enqueueing. |
| 5 | Backend | Public confirmation API, binding/locking, password replacement, session/link invalidation and transactional completion notification. |
| 6 | Backend | Recovery audit writers, metadata allowlists, security sampling and operational diagnostics. |
| 7 | Frontend | Login link, public request route/form, CAPTCHA, localized feedback and safe retry/loading behavior. |
| 8 | Frontend | Public reset/completion routes, early token scrubbing, password confirmation, safe session/account switching and monitoring labels. |
| 9 | Backend | Adversarial API/worker/concurrency, privacy and data-preservation regression coverage. |
| 10 | Frontend | Desktop/mobile/source/bundle and real local Mailpit integration checks, plus paired setup/rollout documentation. |

Each functional commit includes its focused tests; steps 9/10 consolidate the
cross-cutting regression gates rather than postponing all tests to the end.
Before any later migration/local rollout, use an isolated database or restored
copy to verify unchanged pre-existing values and complete operation with the
restricted runtime roles on supported PostgreSQL 16/18. Only explicitly
authorized deployment work may apply the migration to the existing local DB.

Required scenarios include known/unknown emails and equivalent request paths;
CAPTCHA rejection/provider failure; quotas shared across replicas; queue commit
failure; worker restart and concurrent claims; retry with the same link and
expiry; duplicate SMTP delivery; expired/key-missing/invalid/replayed tokens;
two concurrent resets with exactly one success; account credential/role/agency
changes before preparation/send/consumption; deleted/recreated users; password
mismatch, strength/breach behavior and multibyte bcrypt boundaries; full account
transaction rollback; own versus unrelated browser sessions; every role and a
null-agency supervisor; payload cleanup; and absence of secrets in errors, audit,
logs, supervision and browser persistence. Generated links must have the trusted
origin/path and carry the intended reset token only in the fragment.

Browser tests without a backend retain the deterministic `/api/v1/version`
mock and reject other unexpected API calls. Local test processes stay within
eight logical CPUs, including browser/server children. Real integration mail
goes exclusively to the owned local Mailpit instance. Existing accounts/work
are not reseeded, reset or recomputed for these tests.

## Design references

- [Existing session transaction and revocation contract](auth-sessions.md).
- [Shared request counters and trusted client-address boundary](auth-attempt-counters.md).
- [Turnstile environment and hostname rules](turnstile.md).
- [Global-supervisor identity behavior](global-supervisor-auth.md).
- [OWASP Forgot Password Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html),
  consulted 2026-12-01 for the general recovery security boundary. ELETTRA API
  names, quotas, storage/worker design and rollout sequence are project choices.

### Credential changes and reversions

Unreleased migration 017 also adds `users.password_recovery_generation`, a
non-null bigint with a metadata default of zero. A SECURITY INVOKER BEFORE UPDATE
trigger increments NEW only when email, password hash, role or agency changes,
and prevents direct counter rewrites. HMAC bindings include that generation.
Thus changing A to B and back to A cannot revive an old link or queued payload,
even through an older compatible binary, operator SQL, or while recovery is
disabled. This requires no additional rights for existing account mutations.
The application User ORM keeps its existing projection, so disabled binaries
continue accepting the exact pre-017 schema. No existing value is rewritten.

Successful recovery additionally marks sibling proofs invalid and discards
pending reset-link jobs in the account transaction. Other credential changes
make their proofs and payloads immediately unusable through the generation;
workers discard them on inspection and expiry cleanup erases retained payloads.
Profile-name changes leave the generation unchanged.
