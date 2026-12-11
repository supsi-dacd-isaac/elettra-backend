# Email verification contract (steps 1 and 4)

Status: implementation contract, recorded on 2026-12-10 and revised on 2026-12-11
on the paired `feat/email-verification` branches. The
[personal workspace contract](personal-workspaces-contract.md) supersedes the
original single-agency account assumption and contains the current 20-step
implementation sequence. Step 1 defined this contract; step 2 adds the
[optional storage foundations](email-verification-storage.md), migration 018,
ORM/grants and read-only preflight checks. Step 3 adds the
[verification mail service](email-verification-mail.md), with separate settings,
envelopes, templates, worker and maintenance. No verification endpoint,
activation or deployment is implemented yet. Existing registration, login,
[password recovery](password-recovery-contract.md) and supervisor behavior are
unchanged until the later implementation steps are complete. Step 4 changes
documentation only; existing storage/bindings still require adaptation in step 13.

## Account model and compatibility

Keep one personal account with one normalized email identifying at most one
account. An ordinary account can own several private workspaces, initially at
most one per transport company. Two users of the same company have separate
workspaces and no shared private data. Working with another company requires
adding a personal workspace through authenticated Settings, not another account
or mailbox alias. Preserve strip/casefold email identity without collapsing
provider-specific aliases, plus tags or dotted addresses. Verification proves
mailbox control, not employment, company administration or access to another
user's workspace. Public registration continues to grant only `analyst`.

The global supervisor remains an explicit, operator-provisioned, read-only role
with no ordinary workspace. Verification never promotes a user, widens
permissions or grants global access. Workspace selection is separate from account
identity, role and credential generation; it must not invalidate verification or
recovery links. See the [request-context boundary](personal-workspaces-contract.md#request-authorization-and-switching).

| State | Meaning | Access |
| --- | --- | --- |
| `registration_pending` | A bounded registration intent awaiting mailbox proof and completion; not an authenticated `users` account | Public confirmation/reissue flow only |
| `verified_active` | A real account with a recorded verification time for its current email | Account role/session rules and owned-workspace checks |
| `legacy_active` | An account present at the migration boundary, explicitly exempted from mandatory initial verification | Existing eligible access and recovery, with workspace isolation |
| `email_change_pending` | A proposed new address attached to an existing active account | The current address and account remain active until confirmation |
| `expired` / `consumed` / `invalidated` | Terminal registration/proof states, not new user roles | No authority to activate or alter an account |

These are logical states; [step 2 storage](email-verification-storage.md) defines
their initial SQL representation. In
particular, a pending public registration must not create a usable user, reserve
an email permanently, own resources or issue a session. Successful confirmation
creates the real user, marks the current email verified and creates the first
personal workspace in one transaction. Adding a later workspace does not create
another identity or require another mailbox proof.

Migration must explicitly classify existing users as `legacy_active`, without
inventing a verification timestamp. Preserve their UUIDs, password hashes, roles,
legacy agency evidence, sessions, supervision provenance and all saved/running
work. The separate workspace migration follows the
[preflight and exception policy](personal-workspaces-contract.md#migration-preflight-and-exception-policy).
Never rewrite emails, merge users, reseed data or infer verification from old logins.
An ambiguous legacy normalized-email match requires operator resolution; it must
not select an arbitrary account for a link or grant new authority.

An existing account remains grandfathered for its current address. Confirming a
replacement address removes that exemption for the new address. New accounts
cannot acquire the legacy exemption through public or agency-admin APIs, a
feature flag, a role change or disabling mail delivery.

## Registration and confirmation journey

1. Enter name, email and proposed first company, choose a language and complete
   Turnstile.
2. Accept a registration intent and durable delivery job; show **Check your
   email** with a conditional receipt. No account/session is granted yet.
3. Send a verification link valid for **24 hours from request acceptance**.
4. Opening the link displays a completion form, without consuming the proof.
   Show the proved email as read-only. Ask the user to review/edit the name and
   first company and choose the password and confirmation on this page.
5. Explicit submission checks the proof and current account/agency state,
   validates the password and atomically creates the verified analyst account
   and its first personal workspace.
6. Show completion and offer normal login. Do not log in automatically or replace
   an unrelated browser session. After login, additional companies are added
   through Settings without another email verification or password.

The final password is chosen only after mailbox proof. Do not send or persist an
initial password in the pending registration or mail payload. The target
registration form therefore moves its password fields to the completion page.
This is a coordinated request/response change from today's `/auth/register`,
which accepts a password and immediately returns a user profile.

This prevents pre-registration hijacking: an attacker requesting a link for
someone else's email cannot choose credentials that become valid when the
recipient clicks. Request-time name/agency are untrusted suggestions, not
confirmed account attributes. Confirmation requires explicit review and password
entry; a mail scanner, GET, preview or context lookup cannot create an account.
The email must explain that an unsolicited request can be ignored.

## Target public API

These contracts describe target steps 14/15, not endpoints implemented by
the storage/mail steps. In registration/context/completion, `company_id` denotes
the proposed first workspace's company, not exclusive account affiliation or
an authenticated active-workspace selector.

All request models forbid extra fields, bound body/field sizes and redact secret
validation inputs. Language is `en`, `de`, `fr` or `it`, defaulting to `en`.
Public operations do not use an attached bearer credential to choose the target.
Use `Cache-Control: no-store` and `Referrer-Policy: no-referrer` for proof/context
responses. No public endpoint exposes account existence or delivery status.

| Operation | Target body | Success |
| --- | --- | --- |
| `GET /auth/email-verification/config` | No body or email | 200, nonsecret booleans `registration_enabled`, `resend_enabled`, `confirmation_enabled` |
| `POST /auth/register` | `full_name`, `email`, `company_id`, `language`, `captcha_token`; no password or role | 202, `{"status":"accepted"}` |
| `POST /auth/email-verification/resend` | `email`, `language`, `captcha_token` | Same conditional 202 receipt |
| `POST /auth/email-verification/context` | `token` | 200, proved email and editable name/first-company suggestions, no credential or role choice |
| `POST /auth/email-verification/confirm` | `token`, `full_name`, `company_id`, `new_password`, `confirm_password`, `language` | 200, `{"status":"completed"}` |

Context and confirmation above concern public registration only. Email-change
proofs have a separate purpose and bound user/target identity; they cannot be
submitted to create a user or edit an unrelated account. Step 15 will document
the authenticated email-change request and its purpose-specific confirmation
alongside the profile/admin API changes before implementation.

Request ordering is schema validation, shared request quotas, server-side
CAPTCHA, then bounded identity lookup and transactional intent/outbox/audit.
Use Turnstile action `register` for initial registration and
`email_verification_request` for resend. The same environment widget handles
these actions; extend the verifier's explicit action allowlist. Context and
confirmation rely on proof/IP quotas and do not require a new CAPTCHA after
the email has been opened.

For syntactically valid, admitted registration/resend requests, return the same
202 body for a new/pending address and an already-active or otherwise ineligible
address. Queue encrypted, indistinguishable job envelopes and silently discard
ineligible jobs. No user query or delivery occurs after rejected CAPTCHA. Never
replace an active account's password, role or name, alter its workspaces or add
a workspace through anonymous registration.
A 202 acknowledges durable acceptance, not inbox arrival.

| HTTP | Code / behavior |
| --- | --- |
| 400 | `email_verification_invalid`: expired, malformed, consumed, invalidated or ineligible proof; no account-status distinction |
| 403 | Existing `captcha_required`, `captcha_invalid`, `captcha_expired_or_duplicate` |
| 422 | Redacted schema errors or `email_verification_validation` with an allowlisted field/policy reason |
| 429 | Shared quota/cooldown rejection with bounded `Retry-After` seconds |
| 503 | `captcha_unavailable` or `email_verification_unavailable`; fail closed without account creation |

An existing-account conflict detected during confirmation returns the generic
invalid-proof response; it never turns confirmation into password recovery.
Wrong-password login responses remain generic. A pending registration has no
account/password to authenticate, so login must not disclose that it is pending.
Provide a public resend link at login, not an email-existence status hint.

The availability response is independent of any identity and contains no SMTP,
key, queue or account details. Frontend availability checks are advisory; every
operation rechecks its server-side prerequisites. An unavailable/older backend
must not make the frontend fall back to unverified immediate registration.

## Proof, concurrency and delivery invariants

- Generate at least 256 random bits per proof; use an opaque base64url value.
  Store only its digest in proof storage. Bind authority to its distinct purpose,
  registration identity/generation, normalized email and fixed expiration.
- Carry the proof in a URL fragment, capture it in module memory before router,
  session or provider work, then immediately remove it from browser history.
  Send it only in explicit JSON bodies. Do not put it in query strings, URLs
  sent to the API, storage, telemetry, audit metadata, traces or screenshots.
- Context reads never consume proofs, create users or renew expiry. Invalid
  proofs reveal neither account data nor a completion form. Leaving/completing
  the flow clears the in-memory proof; reopening the original email can restore
  an unconsumed valid proof.
- Serialize finalization across all pending intents for the same normalized
  email using shared database state. Enforce uniqueness at the final write,
  including a concurrent administrative creation. At most one account can be
  created; other proofs/intents become unusable without modifying that account.
- Password validation is bounded; recheck proof lifetime and target agency
  eligibility after external validation and before committing. Bad input does
  not spend a still-valid proof. Account and initial workspace creation,
  verification, proof consumption, sibling invalidation and successful audit
  commit or roll back together.
- Lost acknowledgement after commit does not authorize a second activation.
  A replay receives the generic invalid-proof error; normal login resolves the
  completed outcome. Failure to deliver a later notice never undoes activation.
- Reuse the existing mail transport and encrypted outbox/lease mechanisms with
  purpose-separated authenticated context. Do not reinterpret a reset token as
  verification, or extend recovery's 15-minute lifetime to 24 hours. Fixed-purpose
  SQL checks, grants and catalogue validation must be expanded explicitly.
- A committed SMTP retry reuses the prepared proof, original expiry and stable
  Message-ID. Keep the existing maximum three attempts, 30/120-second minimum
  retry delays, 15-second send deadline, bounded leases and stale-worker fencing.
  Delivery is at-least-once; duplicate mail cannot create another account.
- Clear encrypted payloads when terminal. Remove unusable verification proofs,
  expired pending registrations and terminal delivery metadata in bounded
  maintenance batches within 24 hours of becoming unusable. Never delete actual
  users, saved work or supervision history as verification cleanup.

Resending may issue an additional proof for an eligible pending intent; it must
not invalidate earlier usable links, alter proposed metadata or extend the
intent's original 24-hour lifetime. Reissued proofs inherit that intent's original
expiration rather than receiving another 24 hours. A retry/reissue cannot resurrect an expired
intent: start registration again. A new anonymous registration must not cancel
another valid pending intent or modify an existing account. All finalizations
still compete for the same single account identity.

## Abuse limits

Retain the current registration request budgets: 30/IP, 5/email and 5/IP+email
per rolling hour. Add separate persisted resend budgets of 20/IP, 3/email and
3/IP+email per hour, with a 60-second email cooldown. Initial registration and
resend additionally share one outbound verification budget: 3 accepted delivery
intents/email/hour and 300 globally/hour. No actual SMTP result controls admission.
The same budget path runs for eligible and ineligible addresses and is committed
before the public receipt. No worker/process-local counter is sufficient.

Context and confirmation share proof-attempt budgets: 30/IP, 5/proof and
5/IP+proof per 15 minutes, plus 1000 global attempts/hour. Hash quota identities;
do not persist raw addresses, IPs or proofs in counter rows. Quotas are independent
of incorrect-password counters. A rejected attempt cannot create a user, consume
a valid proof or erase earlier request budgets. Provider/storage errors cannot
bypass admission or email verification.

## Existing accounts, changes and recovery

Existing verified/legacy accounts keep the current recovery flow. A password
reset updates only the eligible account's password and sessions; it cannot
create an account, approve a pending registration, change email/role, or add,
move or reassign a workspace.
Pending registration addresses receive the same public recovery receipt as
unknown ones, without a reset link. Verification and reset proofs are rejected
by the other operation even if delivered to the same mailbox.

Self-service email changes must prove the new address before replacing the
current one. Require current-password/re-authentication evidence for initiating
the change. Keep the current address, verification/exemption state, sessions and
owned data intact while pending; expiration/failure does not lock the account.
An anonymous registration or resend cannot initiate or overwrite this change.

Bind email-change proof to the existing UUID, original address, target address
and current credential/authorization generation. A password reset, conflicting
email change, deletion or authorization-role transition invalidates stale
authority. Adding/selecting another owned workspace is not such a transition.
Step 13 adapts the current company/generation bindings with explicit handling
of outstanding pre-transition proofs; it must not weaken credential checks.
Successful confirmation checks normalized target uniqueness, changes the email,
records its verification, revokes affected sessions, invalidates old proofs/jobs
and queues a notification to the old address in one audited transaction. It
never reassigns user-owned resources. A prior verification cannot be copied to
a different address, including through an explicitly authorized administrative
update. It applies to the account across all its personal workspaces.

Admin-created ordinary accounts use a mailbox-proof invitation/completion path;
an admin cannot mark them verified or legacy. Public confirmation cannot change
the invitation's authorized account role/initial-company choice. Acceptance
creates a separate recipient-owned initial workspace and must revalidate the
inviter's explicit administrative scope. Merely owning/selecting a workspace
for the same company grants no authority over other accounts. The invitation
does not provide access to the inviter's workspace. Global supervisors
remain operator-provisioned; new provisioning must explicitly distinguish
mailbox-proved verification from an audited operator exemption. Never label an
operator exemption as a completed email proof. Existing supervisors retain the
migration-bound legacy behavior and their current inspection-only permissions.

## Configuration and deployment boundary

Use the dedicated opt-in `email_verification` configuration implemented in step 3;
API activation and fail-closed routing remain target steps 14/15.
Disabling/unconfigured mail must refuse new public registrations and reissues
with 503; it must not fall back to immediately active accounts. Existing eligible
users can still log in
and use previously configured password recovery. Disabling reissues does not
invalidate a committed, unexpired proof when confirmation dependencies are ready.

Verification and password recovery have independent availability flags. Enabling
verification requires valid mail/cryptographic settings and matching Turnstile
mode even when password recovery is disabled; sharing a transport or worker
must not force the public password-reset feature on.

Once the new storage is required, API/worker startup and readiness must validate
the exact compatible catalogue, purpose vocabulary and restricted grants.
Application processes never migrate or grant permissions automatically. Old
workers/binaries that reject the expanded catalogue must not run alongside the
new schema. Later steps must supply an explicit coordinated rollout and rollback
runbook; rollback never drops account data or silently trusts pending identities.

Local delivery uses non-relaying Mailpit and official Turnstile test keys. Real
staging/production require their own matching Turnstile mode/keys/hostnames,
HTTPS frontend `/elettra/` URL and approved certificate-verified SMTP. The old
HTTP staging URL does not meet the real-mode mail-link contract. Pending requests
must not accept arbitrary redirect URLs, recipients or client-selected senders.

No credentials, encryption/binding keys, private DSNs or recovery/verification
proofs belong in Git, build arguments, frontend runtime JSON, image layers or
release artifacts. Frontend receives only the public sitekey/mode and necessary
availability settings. The existing institutional sender literal and its Git
history are a separate publication/privacy decision; this document neither
removes it nor adds any institutional credential.

## Acceptance and implementation sequence

Each functional commit includes its dedicated regressions. SQL/grant/migration
tests use disposable supported PostgreSQL versions and preserved-data
fingerprints. SMTP/worker tests cover four languages, redaction, retry fencing,
expiry and cleanup. Source/bundle browser cases cover mobile, mail scanners,
fragment scrubbing, duplicate submissions, navigation and unrelated sessions.

Real-stack tests use only an owned isolated database, restricted API/worker
identities, compiled frontend and Mailpit, with synthetic accounts. Include
pre-registration hijacking, normalized-email races, wrong-purpose tokens,
expired/deleted/changed initial companies, legacy ambiguities, administrative
invitation authority changes, workspace switches during delivery/completion and
recovery/email-change interleavings. Preserve all existing
business rows, running jobs, legacy access and supervisor restrictions.

The original nine-step sequence is superseded by the
[current combined implementation commits](personal-workspaces-contract.md#implementation-commits-and-acceptance):
steps 1–3 are the existing foundations, step 4 revises the contract, steps 5–12
prepare migration/workspace behavior, step 13 adapts mail/recovery, steps 14–17
complete verification APIs/frontend, and steps 18–20 finish transition, validation
and documentation. Historical step numbers in the separate password-recovery
project remain that project's sequence.

Work stays local. This contract does not authorize applying migrations to the
running database, configuring institutional SMTP, sending real mail, pushing,
creating RC tags or deploying staging/production. Those remain later operations.
