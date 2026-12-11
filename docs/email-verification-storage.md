# Email verification storage (step 2)

Migration `018_email_verification.sql`, the ORM mappings and read-only catalogue
checks implement the storage portion of the
[verification contract](email-verification-contract.md). No mail sender,
verification endpoint, registration replacement, authentication gate or feature
activation is added by the storage step. The separate
[step 3 mail service](email-verification-mail.md) builds on these foundations.
The frontend is unchanged.

Step 4's [personal workspace contract](personal-workspaces-contract.md) revises
the target account model and implementation sequence. This page records the
unchanged step 2 schema: its agency references, bindings and grants need explicit
workspace adaptation in step 13. Registration's company will designate the
first personal workspace, not an exclusive account affiliation.

## Existing databases and the legacy boundary

Apply the incremental migration as the migration owner, after schema 017, during
the later coordinated cutover. It has a five-second lock timeout and a
thirty-second statement timeout and runs in one transaction. Startup never
migrates a database or assigns service-login memberships.

On its first application, the migration copies each existing user's UUID and
exact email into a new identity table with state `legacy_active` and a NULL
verification timestamp. A SHARE lock on `users` holds the snapshot boundary
until commit. No original user column, password hash, role, agency, session,
audit/provenance, saved result, running work or sequence is changed. Existing
imperfect addresses are preserved rather than retrospectively validated.

Reapplication preserves populated verification tables and never classifies
users added after that boundary as legacy. A partial set of tables is rejected
and rolled back. SQL guards prevent inserting another legacy exemption after
the initial snapshot or rewriting an existing one. Runtime groups cannot create
an operator exemption; that remains an explicit operator workflow for step 15.
The ordinary API/worker/maintenance principals must not own these tables or guards.

Do not deploy this partial feature or apply 018 to the live stack yet. Until
step 14, the existing registration endpoint still creates ordinary users without
verification metadata. The eventual cutover must prevent old registration
handlers from creating users between the snapshot and the new mandatory
completion flow. Never rerun the migration to grandfather those later users.

The canonical `db/elettra_schema.sql` includes the exact incremental block.
`scripts/prepare_init_schema.sh` regenerates `db/elettra_schema_init.sql` from it.
Both complete files are for empty databases, not upgrades or restoration over
an existing application database. The production Docker allow-list and image
smoke check include the incremental 018 file.

## Tables and integrity

| Table / ORM mapping | Purpose |
| --- | --- |
| `email_verification_accounts` / `EmailVerificationAccounts` | Current verified-address evidence, the immutable migration-bound legacy exemption, or an explicit operator exemption; FK to the actual user |
| `email_verification_requests` / `EmailVerificationRequests` | Pending registration, address change or administrative invitation; no usable account or password is created |
| `email_verification_jobs` / `EmailVerificationJobs` | Persistent, purpose-separated verification mail and address-change notices, with bounded claims and retries |
| `email_verification_tokens` / `EmailVerificationTokens` | Digests and bindings for single-use proofs, tied to one exact delivery job and request |

Identity rows retain the address they attest to. Non-legacy identities require
a bounded address matching the current user; verified rows require a finite
verification time. Legacy snapshots have no fabricated proof timestamp. Identity
rows cannot be reassigned, backdated or deleted while the user still exists.
They do not change when the existing account changes another field; the later
authentication/email-change implementation must check the address binding.

Requests store a 32-byte email identity hash and optional credential binding,
key-version identifiers, typed purpose/authority references and a fixed-size
encrypted envelope. Registration permits only analyst intent; an invitation
requires an inviter, agency, ordinary role and binding; an address change
requires an existing target user and binding. No cleartext recipient, proposed
name, password or proof is stored in the pending-request columns.

Request lifetime is exactly 24 hours. Identity, purpose, authority, original
envelope and deadline are immutable while pending. Consumption or invalidation
is one-way, cannot be future-dated and clears the encrypted payload atomically.
Context reads and resends have no SQL right to renew or retarget the request.

Job payloads have the same fixed 4112-byte ciphertext shape and 12-byte nonce as
the existing encrypted mail envelope. [Step 3](email-verification-mail.md) implements encryption/delivery;
SQL shape checks alone are not a cryptographic check. Claim count is at most
three, leases at most 60 seconds and never past the deadline. Claim transitions,
preparation, immutable prepared payloads and terminal redaction are guarded.
The worker additionally fences updates with its captured lease UUID.

A composite FK fixes each job's request, purpose, original acceptance and expiry.
Resent jobs may be created later but inherit the original request's deadline.
Unknown/ineligible-address jobs can have a NULL request identity for a uniform
public response, but cannot produce a usable proof. Address-change notices are
distinct from verification links and cannot mint verification tokens.

Proof storage contains only a unique 32-byte digest, binding and key version;
there is at most one proof per job. A composite FK fixes the job/request/purpose,
delivery kind, creation and expiry. Proofs cannot be retargeted, extended,
consumed twice or reopened. Recovery's tables, allowed purposes and 15-minute
deadlines remain unchanged: verification does not broaden reset authority.

Expired/finalized request, job and token scans have dedicated indexes, including
the earliest unusable timestamp for retention. Live requests/proofs cannot be
deleted by maintenance, and maintenance cannot prematurely invalidate a live
intent. Pending address-change notices also protect their parent request until
delivery becomes terminal or expires. Terminal dummy jobs without a usable proof
can be removed before the original deadline. Pending secrets can be cleared after expiry. Deleting an unusable
request cascades only into its new mail/proof children; deleting a real user
can remove its verification records without blocking account deletion. There
is no reverse cascade from verification storage into users or business data.
Step 3 implements bounded cleanup commands; scheduling remains a later deployment
task. No cleanup service starts as a result of this documentation.

## Restricted NOLOGIN groups

The migration creates groups but does not create credentials or grant membership
to real service logins. Deployment must provision those separately.

| Group | Allowed scope |
| --- | --- |
| `elettra_verification_api` | Read verification requests/proofs and account evidence; enqueue mail; finalize requests/proofs and cancel mail. Cannot mint proofs, read mail ciphertext, delete verification rows or claim jobs. Existing user-creation/business/audit permissions remain separate. |
| `elettra_verification_worker` | Read bound requests/account snapshots, claim/prepare jobs and insert proof digests. Cannot consume proofs, create user accounts, change passwords, finalize pending requests or enqueue arbitrary mail. |
| `elettra_verification_maintainer` | Read cleanup metadata, redact expired requests and delete unusable request/job/proof rows. Cannot read token digests, encrypted payloads, account emails or passwords, or edit account evidence. |

API/worker groups receive only the explicit user identity/credential-binding
read columns needed for later operations; maintenance reads user/agency IDs for
cascade guards. These grants contain no business-table mutation privileges.
PUBLIC, existing audit groups and existing recovery groups receive no new
verification rights. Step 3 uses separate verification delivery/maintenance
processes and identities; an existing recovery worker receives no verification
access. Combining both in a future process would require explicit joint
privilege validation.

## Read-only startup and service validation

The existing supervision probe now reads verification metadata in the same SQL
catalogue snapshot used by startup and administrator readiness. It reads no
verification payloads, account emails, proof digests or mail contents.

- **Absent 018, disabled:** preserves the supported pre-018 behavior.
- **Installed 018, disabled:** still requires all four complete tables, ORM
  types/defaults, validated/enforced checks, FK/uniqueness/indexes, exact invoker
  guards and safe effective NOLOGIN-group grants. Partial or weakened storage
  fails even while disabled.
- **Explicit enabled preflight:** `validate_supervision_schema(...,
  email_verification_enabled=True)` additionally requires 018 and the API
  principal's effective rights. Step 3 adds typed mail-service configuration;
  API activation and route wiring remain later steps.

`validate_email_verification_storage(session, principal='api'|'worker'|'maintainer')`
supplies the separate service preflight. It rejects privilege escalation through
current/session identities, owners, elevated/inherited capabilities, schema
creation, replication control, grant options, definer guards, and unexpected
business/history privileges for workers/maintenance. SQL/provider diagnostics
are not echoed by public storage errors. Operator-only catalogue inspection can
use `principal=None`; it does not certify an owner as a safe runtime identity.

## Verification

With the backend virtualenv, Docker and the cached official images:

```bash
bash scripts/test_supervision_schema.sh --email-verification
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --email-verification
```

The fixed runner owns a temporary loopback PostgreSQL database named
`elettra_supervision_tests`, uses bounded tmpfs and at most eight allowed CPUs,
and removes its container on exit. It never loads an application database URL,
mounts application volumes, sends mail or applies a migration to the live stack.
The suite includes existing supervision/recovery/global-identity regressions,
empty-init/incremental parity and regeneration, original typed-data fingerprints,
all roles, one-time grandfathering, exact restricted-principal checks, malformed
storage, redaction, deadline/purpose/FK guards, concurrent consumption and leases.

### Recorded local verification, 2026-12-10

| Check | Result |
| --- | --- |
| Dedicated verification storage/runtime cases on PostgreSQL 18 | 43 passed |
| Expanded supervision/recovery/verification storage gate on PostgreSQL 18 | 189 passed |
| Same expanded gate on PostgreSQL 16 | 189 passed |
| Additional offline readiness/runtime-secret/container-release/Turnstile cases | 135 passed; one shared-TestClient case excluded from this fixture-free invocation |
| Canonical/init regeneration, Docker migration allow-list, syntax and relative documentation links | Passed |

The expanded gates include the dedicated cases; these counts are not disjoint.
Offline readiness tests use the normal unit-test setting to avoid unrelated
startup job reconciliation. SQL gates use the real storage/grant validators,
restricted logins and owned temporary databases, without a verification bypass.
The existing passlib `crypt` deprecation warning remains unchanged. No frontend
or complete scientific-backend suite was rerun for this backend storage step.
The live application database was not migrated, services were not restarted,
and institutional SMTP/verification activation were not attempted.
