# Supervisor authorization and operator provisioning (step 3)

The accepted [agency-independent follow-up](global-supervisor-contract.md) replaces
the affiliation requirement described here after its remaining steps are
implemented. The current operator command still requires an affiliated target;
new global creation/conversion and explicit-agency demotion are pending. This
contract update does not promote, demote or detach an existing account.

Step 3 implemented the authorization part of the
[supervision contract](supervision-contract.md), on top of
[migration 013](supervision-schema.md). Step 4 now adds
[session issuance, revocation and account/security recording](auth-sessions.md).
Step 5 adds [work event producers](work-audit.md), and step 6 adds
[global inspection APIs](supervision-api.md). The frontend remains pending. No
supervisor is provisioned by installation, startup or these tests.

## Server-side boundary

`require_admin` accepts only `admin`; `require_analyst` accepts `analyst` and
`admin`; the new `require_supervisor` accepts only `supervisor`. Administrators
do not inherit supervision. Unknown role requirements fail when registered and
unknown stored roles fail authentication. Account-creation/update schemas keep
their ordinary-role enum; adding a database value never opens HTTP promotion.

Authenticated requests always resolve the current user from the database. Signed
claims cannot choose a role, owner or agency. After credential/session validation,
supervisor requests must match an explicitly reviewed method and route template
in [supervisor_permissions.py](../app/core/supervisor_permissions.py).
Matching a path prefix or using GET is insufficient. New authenticated routes
are denied to supervisors until deliberately reviewed and added to the allowlist.

Existing approved routes are:

| Method | Route | Permitted effect |
| --- | --- | --- |
| GET | `/auth/me` | Read own profile |
| PUT | `/auth/me` | Edit own name/email using the existing restricted schema |
| PUT | `/auth/me/password` | Change own password with existing password verification |
| POST | `/auth/logout` | End the calling session (implemented in step 4) |
| GET | `/api/v1/agency/agencies/{agency_id}` | Read an agency identity |
| GET | `/api/v1/user/bus-manufacturers/` | Read shared manufacturer references |
| GET | `/api/v1/user/bus-manufacturers/{manufacturer_id}/models` | Read shared model references |
| GET | `/api/v1/gtfs/datasets` | Read the affiliated agency's dataset catalogue |
| GET | `/api/v1/economic/defaults` | Read static local economic defaults |
| GET | `/api/v1/supervision/...` | The thirteen explicit read routes in the v1 API contract |

All other existing authenticated routes return `403` for a valid supervisor
session, including private-work GETs, own-account deletion, routing, weather,
external LCA calls, economic/annual calculations, previews, cache/result updates,
run submission and all business mutations. Missing/invalid sessions return `401`
first. Existing public registration/login/catalogue/health endpoints retain
their public contract and CAPTCHA protections. Global inspection uses the
dedicated step-6 APIs; ordinary routers retain their ownership scope.

Ordinary users retain their existing ownership/agency scope. Agency-admin user
lists exclude supervisors; reads and updates of a supervisor return `404`,
including password resets and demotion. The update query locks the target row
and rechecks its role, preventing a stale admin edit from overwriting an account
concurrently promoted by an operator. Own-account deletion also locks/reloads the
current account and rejects a supervisor. No agency-deletion or affiliation-edit
HTTP route currently exists; adding one requires preserving the supervisor's
affiliation and the operator boundary from the contract.

## Session validation prerequisite

Role changes must not make an old bearer token a new global credential. Step 3
therefore introduces the validity checks needed for operator revocation:

- A token containing `sid` must have a valid UUID session, `iat`/`exp`, the same
  live user, unexpired stored expiry, and no revocation. A token cannot extend
  the stored session lifetime or predate its creation (timestamps compare at
  JWT second precision). Session expiry uses database time.
- A supervisor never accepts a legacy token without `sid`. The step-3
  transitional reader accepted ordinary legacy tokens before activation; the
  current step-4 runtime requires activation before startup.
- Once activated, all legacy tokens are rejected, including after demotion.
  Missing activation metadata or storage failures never authorize a request.
- Login issuance and profile/password/logout revocation are implemented in step
  4. Use its coordinated deployment/activation procedure rather than manually
  changing activation timestamps or serving old and new backend revisions together.

This is a persisted transition boundary, not a request flag or a CAPTCHA bypass.
It does not retrofit historical sessions, record logins or update last-seen time.

## Operator command

The CLI uses an explicit `SUPERVISION_OPERATOR_DATABASE_URL` environment variable.
It never falls back to application credentials or loads application `.env`
configuration. Both the current and authenticated database identities must be
the migration owner (or a member of the owning roles) for users and audit events.
The restricted application login fails this check, even if it can update ordinary
user rows. The command exposes no HTTP route and grants no database memberships.

After the later session-auth activation, with operator credentials supplied
securely in the environment:

```bash
python -m scripts.manage_supervisor \
  --user-id '<existing-user-uuid>' --role supervisor \
  --reason 'Approved cross-agency supervision'

# Remove supervision, assigning an ordinary role explicitly:
python -m scripts.manage_supervisor \
  --user-id '<existing-user-uuid>' --role analyst \
  --reason 'Supervision assignment completed'
```

The target is an exact UUID with a valid existing agency. A reason of 1–300
printable characters is required and visible in the audit register; it must not
contain credentials. The command grants/removes supervision, not arbitrary
ordinary-to-ordinary role management. Repeating an already-applied role is a
no-op, with `changed: false`, without duplicate events or session changes.

One transaction locks activation state and target account, changes the role,
revokes all not-yet-ended sessions, inserts `account.role_changed` and one
`auth.session_revoked` per affected session, then commits. Audit events preserve
the target/agency context, previous/new role, operator database identity, reason
and operation UUID. No system actor is misrepresented as a logged-in person.
Event insertion failure rolls back the role and revocations; concurrent calls
serialize. An acknowledged success prints JSON with the target, transition,
operation UUID and revoked-session count, never the DSN or audit reason. Exit
codes are 0 for acknowledged success/no-op, 2 for arguments/prerequisites, 1 for
unacknowledged database/runtime failures. Check the actual role/events after an
unacknowledged commit before retrying; do not assume a network error proves a
rollback. Driver exceptions and credentials are not echoed.

## Isolated verification

```bash
bash scripts/test_supervision_schema.sh --authorization
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  bash scripts/test_supervision_schema.sh --authorization
bash scripts/test_auth_counters.sh
```

The fixed authorization mode adds offline HTTP tests across the entire current
authenticated route inventory, future-route default denial, role-capability
checks, CLI argument/redaction checks and real PostgreSQL provisioning/API
regressions. SQL tests reuse the guarded `elettra_supervision_tests` fixture;
no deployment database or supervisor account is touched. Tests cover atomic
rollback, concurrent promotion/admin editing, all-device revocation, replay after
promotion/demotion, malformed/missing/expired/foreign sessions, and prevention of
JWT lifetime extension. Existing CAPTCHA/login budgets remain independently
tested. Full application/browser/build checks remain a later release gate.

Local validation on 2026-11-27: authorization mode passed 265 tests on
PostgreSQL 18 and the same 265 on PostgreSQL 16, including the step-2 schema
regressions. The independent authentication/CAPTCHA runner passed 239 tests.
No deployment account was promoted, activation timestamp changed, or deployment
database migrated; all role/session mutations used the disposable SQL fixture.
