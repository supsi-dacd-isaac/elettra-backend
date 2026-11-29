# Global-supervisor authentication (follow-up step 3)

Step 3 implements authentication/account/audit support for the
[agency-independent supervisor contract](global-supervisor-contract.md), using
[storage expansion 016](global-supervisor-schema.md). It changes no migration,
existing database row or deployed account in that implementation step.
[Operator conversion/provisioning](global-supervisor-provisioning.md),
[monitoring](global-supervisor-monitoring.md) and the
[frontend](global-supervisor-frontend.md) are implemented in steps 4–6.
See [final verification](global-supervisor-verification.md) and the
[coordinated cutover](global-supervisor-cutover.md) for operational status.

## Current verified identity

A global identity is exactly the current database role `supervisor` with
`company_id = NULL`. Missing ordinary affiliation, unknown roles, blank/missing
agency labels or stale client/JWT agency values cannot create a global identity.
Ordinary users still require a valid agency. The backend resolves current context
on every authenticated request and never grants authority from a login-role
snapshot, cached browser role, claimed JWT role or resource-agency filter.

`verified_identity_agency` is shared by login issuance, account activity,
authenticated rejection auditing and request-bound work actors. A global identity
returns a null ID/name pair without querying GTFS agencies or reusing an internal
former-agency display hint. Agency-bound identities keep their verified bounded
labels. Invalid ordinary context fails closed with redacted errors; it cannot
become an anonymous/global actor or gain a workspace through absent data.

## New and existing sessions

Login still serializes credential checks and session creation on the user row.
Session insertion, successful login audit and failure-window clearing commit in
one transaction. No token is returned after an audit/session failure. Existing
request budgets remain independently durable. CAPTCHA thresholds, provider
handling, token claims, expiry and sampling policies are unchanged.

| Identity at new login | Stored login role | Stored agency snapshot |
| --- | --- | --- |
| Global supervisor | `supervisor` | Both fields null |
| Ordinary role | Current ordinary role | Complete verified agency pair |
| Still-affiliated supervisor during expansion | Legacy null role | Existing verified agency pair |

The third row is transitional compatibility with the already-affiliated model;
it does not fabricate a past role or convert that account. The future audited
operator workflow will explicitly detach the account and revoke its sessions.
The final cutover constraint then prevents affiliated supervisors.

Old sessions with null `role_at_login` remain readable and valid under their
existing binding rules, including recorded agency snapshots for old supervisors.
Their role/agency snapshots are never backfilled or rewritten by authentication.
The current user, session UUID, expiry/revocation and role still decide access.
A historical `admin` snapshot or JWT claim cannot elevate a current viewer or
supervisor. Global supervisors still reject legacy JWTs without a bound session.

Presence remains throttled and uses database time. Explicit logout ends only
the current device. Email/password changes revoke all affected sessions atomically;
name-only changes leave sessions valid. Password/login concurrency and a saturated
single-connection pool retain the existing serialization/release guarantees.
There is no bulk logout, activation reset, key rotation or history-floor change.

## Profile and public boundaries

`GET /auth/me` and the existing successful self-update response retain their
fields. `company_id` is an explicit required nullable response property, accepted
as null only for a supervisor. Ordinary profile responses remain agency-bound.
The shared read DTO excludes hashes, tokens and arbitrary ORM attributes.

Input schemas remain separate: public registration and agency account creation
still require an agency; registration creates an analyst. Self-profile updates
still accept only name/email. A supervisor cannot choose a role or affiliation,
reset another account or delete itself through the self-service API. Ordinary
administrators do not acquire global permissions. The complete authenticated
route inventory is tested for both global and affiliated supervisors; unreviewed
routes, calculations and business mutations remain forbidden.

## Actor scope and resource attribution

Global login, logout, profile events, revocations and authenticated denials store
`actor_kind=user`, the verified user UUID and role, and null actor-agency fields.
They are not anonymous/system events and do not mark healthy audit storage as
failed just because the actor has no agency. Incorrect-password/CAPTCHA rejection
semantics remain anonymous and pseudonymous, even for an existing global account.

The request-bound `WorkActor` permits the global agency pair. Dedicated detail
reads continue to audit the actual saved owner and work agency independently of
the global actor. A supervisor inspecting its own old agency-attributed work or
another agency's saved work does not relabel it as global, alter payloads or
acquire permission to edit it. Audit failure withholds private detail data.

No read/list query, saved-work attribution resolver, ownership rule, resource
schema or provenance population is changed here. Full global-user inclusion,
counts/filters and explicit global-versus-unknown display are step 5. The frontend
identity/cache/header/profile changes remain step 6; this commit is not a claim
that every global monitoring surface is already ready for deployment.

## Preservation and verification boundary

No SQL file, initializer, grant, migration or live account is modified in step 3.
The full restored-copy preservation evidence recorded for migration 016 in step 2
continues to apply to the identical SQL. All real HTTP/SQL regressions run against
the explicitly guarded disposable `elettra_supervision_tests` database.

Use the fixed test mode with locked dependencies and at most eight allowed CPUs:

```bash
bash scripts/test_supervision_schema.sh --global-auth
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  bash scripts/test_supervision_schema.sh --global-auth
```

The fixture points both authentication and supervision connection factories at
the same isolated DB. Only provider/breach-network boundaries are doubled; auth,
JWT/session checks, rollback, permissions and audit writes use real application
handlers and SQL. Existing saved business tables and raw result/parameter values
are compared around global inspection and refused mutation; legitimate session/
audit/request-counter writes are accounted for separately. No deployment DSN or
real operator provisioning is used to create global test identities.

Before committing, run the complete isolated backend suite and the real
compiled-frontend/API integration for existing affiliated clients. Those checks
do not replace the later global monitoring/UI gates or native release-image,
provider, staging and production validation. Existing local services and the
agency-affiliated local supervisor remain unchanged until the reviewed cutover.

## Verification recorded on 2026-11-29

The dedicated global/ordinary/legacy authentication gate passed **382 tests on
PostgreSQL 18 and 382 on PostgreSQL 16**, with one dependency deprecation warning
per run. The complete isolated backend suite passed **2135 tests, 74 skipped,
five warnings**. Skips require optional private/scientific/provider configuration.

The compiled frontend against the real expanded-schema API, restricted PostgreSQL
and MinIO passed **18 desktop/mobile integration cases**. These are existing
agency-affiliated client flows; a complete global UI is not claimed before steps
5–6. Source frontend code was unchanged. No new migration or native release image
was built/published, and no live account/session was converted or revoked.

The SQL for migration 016 still matches the fingerprint in the step-2 restored
copy proof (31 tables and 20,961,236 original rows preserved). New real HTTP/SQL
regressions additionally compare all saved business-table contents around global
inspection of recorded own/foreign work, rejected mutations and failed private
read auditing. No saved values, ownership, historical agency or provenance are
rewritten. The local database remains before expansion 016 and the local services
remain running on the existing deployed baseline.
