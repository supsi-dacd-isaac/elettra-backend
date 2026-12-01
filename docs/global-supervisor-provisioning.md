# Global-supervisor operator workflow (follow-up step 4)

This step implements direct creation, ordinary-account promotion, conversion of
an affiliated supervisor, and explicit demotion on
`codex/captcha-monitoring-supervisor`. It builds on [storage 016](global-supervisor-schema.md)
and [global authentication](global-supervisor-auth.md). It changes no deployed
schema or account in the step-4 implementation commit.
[Monitoring/provenance](global-supervisor-monitoring.md) and the
[frontend](global-supervisor-frontend.md) are implemented in steps 5–6. Later
[verification](global-supervisor-verification.md) and the
[coordinated cutover](global-supervisor-cutover.md) record operational status.

## Preconditions and credentials

Use only explicit `SUPERVISION_OPERATOR_DATABASE_URL` credentials belonging to
the migration owner of `users`, `audit_events` and
`supervision_agency_provenance`, through both the session and current database
identities. Runtime/maintenance credentials cannot provision supervisors. The
CLI does not load application settings, application `.env` files or the runtime
DSN, and exposes no HTTP endpoint. Apply incremental migrations 013–016 and
activate session-bound authentication first; never use destructive initialization
on an existing database.

Perform conversions in a **maintenance window after draining application,
background and retention writers**. This is also required for the whole-database
baseline/comparison. A request accepted before conversion must not resume later
and create a legacy resource using a stale identity. Database locks wait for
already-writing transactions and prevent evidence changing during capture;
they cannot drain jobs which have not started a database write. This command
neither stops running services nor cancels accepted jobs for the operator.
Step 8 will coordinate this procedure for the actual local installation.

Transactions use a five-second lock timeout and a sixty-second statement timeout.
They lock activation state, acquire an exclusive `users` table lock before any
target-row lock, then lock the target. This order serializes concurrent logins,
profile edits and operators without upgrading a lock behind a blocked user-row
writer. Plain user reads remain available. Attribution capture takes share locks
on the business context/evidence tables; unrelated writes wait during this rare
operator action. A timeout or database failure is not an acknowledged success.

## Commands

Supply operator credentials securely in the environment; never put the DSN or a
password in shell arguments, audit reasons or committed files.

```bash
# Promote an existing account, or detach an affiliated legacy supervisor:
python -m scripts.manage_supervisor \
  --user-id '<exact-existing-user-uuid>' --role supervisor \
  --reason 'Approved global supervision'

# Create a new identity with no agency:
python -m scripts.manage_supervisor --create --role supervisor \
  --email '<new-email>' --full-name '<name>' \
  --password-file '<protected-password-file>' \
  --reason 'Approved new global supervisor'

# Remove supervision; the destination is always explicit:
python -m scripts.manage_supervisor \
  --user-id '<exact-existing-supervisor-uuid>' --role analyst \
  --agency-id '<exact-existing-agency-uuid>' \
  --reason 'Supervision assignment completed'
```

Creation accepts an owned regular UTF-8 password file with mode `0600` or stricter,
without following symlinks or accepting FIFOs. A single final newline is removed.
Without a file, an interactive terminal prompts twice with hidden input; a
noninteractive process fails instead of hanging. There is no plaintext password
argument. Normal password-strength and breach checks apply, with a maximum of
72 UTF-8 bytes to prevent bcrypt truncation. Only a bcrypt hash is persisted.
The email is validated and normalized to lowercase. A case-insensitive match
against an existing account refuses creation: it never resets a password,
reassigns an account or changes an existing UUID/name/creation time.

A nonblank, printable reason of 1–300 characters is mandatory. Demotion accepts
only `admin`, `analyst` or `viewer` and a valid explicit agency. Former affiliation
is never restored implicitly. A supervisor target rejects `--agency-id`.
Ordinary-to-ordinary reassignment remains outside this workflow.

## Atomic transition and provenance

For an existing account, one transaction:

1. Inventories consistently derived legacy resource contexts **before** clearing
   the old affiliation. It uses the existing conservative work-context resolver,
   including indirect owners through models, buses, shifts, saved optimization
   references, yearly analyses and elevation jobs.
2. Appends immutable `supervision_agency_provenance` rows for known owners and
   verified `derived_current` contexts across all supported resource kinds.
   Conflicting/invalid/unknown evidence is not guessed. If removing the owner's
   agency could turn an ambiguous agency context into false certainty without
   existing consistent provenance to retain its meaning, the whole conversion
   is refused without changes; no business-data repair is attempted.
   Existing real creation
   snapshots are untouched. An unavailable agency label aborts conversion.
3. Changes only `users.role` and `users.company_id`; promotion/conversion results
   in `supervisor` plus SQL null. Ownership, password hash, UUID, creation time,
   all business JSON/results and all other account fields remain unchanged.
4. Ends that user's outstanding sessions. Legacy snapshots, role-at-login,
   timestamps, IDs and already-ended sessions are unchanged apart from the two
   reviewed end fields on outstanding sessions. Other users' sessions stay valid.
5. Appends one `account.role_changed`, or `account.agency_changed` for a legacy
   supervisor whose role already matches, and one `auth.session_revoked` per
   ended session, with one operation UUID. The account event describes the new
   scope; revocation events retain each session's own recorded agency.

The transition metadata retains previous/new roles and affiliation labels,
reason, operator database identity, revoked-session count and provenance count.
The public metadata projection permits typed role/agency/count fields while
keeping free-text reasons, operator credentials and unrecognized fields private.
Creation appends `account.created` in the same transaction as the new account,
with no fake agency or login/session. Actors are explicitly `system`.

Any provenance/audit failure rolls back the account and session changes as well.
A repeated completed global conversion is a no-op with no new events, provenance
or revocations. An existing provenance row is never updated or deleted, including
a later demotion/re-promotion; the original capture remains historical evidence
independent of audit retention. No business payload or immutable
`*_at_creation` field is backfilled. **Reading/filtering this provenance in the
monitoring API is implemented in [step 5](global-supervisor-monitoring.md)**; this commit does not claim completed global
monitoring or UI support.

Success/no-op prints JSON with target/operation IDs, roles, previous/current
agency IDs, change status and counts. It excludes password/hash, DSN and reason.
Exit codes remain 0 for acknowledged success/no-op, 2 for invalid inputs or
prerequisites, and 1 for an unacknowledged runtime/database failure. After a
connection error around commit, inspect the target and operation through operator
credentials before retrying; the client cannot infer rollback from lost contact.

## Verification

The fixed disposable runner supports:

```bash
bash scripts/test_supervision_schema.sh --global-provisioning
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  bash scripts/test_supervision_schema.sh --global-provisioning
```

Permanent regressions cover all ordinary-role promotions, legacy conversion,
explicit demotion, first-provenance retention, idempotency, concurrent operators
and login, creation/login/duplicate refusal, private CLI input, owner separation,
invalid inputs and rollback after real database constraint failures. Full typed
row hashing covers **all tables**, plus foreign keys, sequences and large objects.
Tests separately verify the exact allowed target/session/event/provenance delta;
other rows in those same tables are compared too. An adversarial proof test
changes an unrelated user and verifies that the comparison rejects it.

The restore-only rehearsal can also exercise the real operator service:

```bash
python scripts/test_global_supervisor_copy.py \
  --backup '<protected-existing-backup.dump>' \
  --output '<new-private-evidence-directory>' \
  --convert-user '<exact-user-uuid-in-the-copy>'
```

This runner creates and owns its isolated PostgreSQL container/volume, exposes a
random loopback port and takes no deployment DSN. It verifies migration 016 and
repeatability, then conversion and repeatability. All original typed table
contents are hashed; only the exact reviewed account/session fields and verified
new operation rows are allowed to differ. The source database is never connected
to or modified. Evidence/error files are private; cleanup removes only the owned
container/volume. PostgreSQL readiness checks TCP to avoid its temporary init
server. Test containers permit 512 MiB of temporary database storage and emit
server diagnostics on failure instead of hiding recovery/storage errors.

The dedicated suite passed **153 tests on PostgreSQL 18 and 153 on PostgreSQL
16**, with one dependency deprecation warning per run. A final independent
CLI/privacy/identity/copy-guard run passed **72 tests**, with the same dependency
warning. The complete isolated backend suite passed **2165 tests, 74 skipped,
five warnings**; skips require explicitly configured private datasets/models or
provider credentials and are not replaced with scientific stubs.

The compiled frontend with real API/PostgreSQL/MinIO passed **18 desktop/mobile
integration tests**. This existing paired-release baseline deliberately uses an
expansion-era affiliated supervisor, while the dedicated suites cover actual
global operator transitions and login. Complete global list/filter/provenance
presentation and global UI integration remain steps 5–6. Only the external
CAPTCHA/password-provider boundaries are doubled. Expected audit-failure/retry
scenarios were verified; no proxy connection-refused or unmocked-request failures
were found.

Final evidence is retained in ignored frontend files/directories:
`logs/global-supervisor-step4-pg18-verified.log`,
`logs/global-supervisor-step4-pg16-verified.log`,
`logs/global-supervisor-step4-cli-privacy-guards.log`,
`logs/global-supervisor-step4-backend-verified-20261129/`,
`logs/global-supervisor-step4-live-20261129/`, and
`logs/global-supervisor-step4-restored-copy-tcp.log`. No serving application was restarted and no deployment schema,
account, activation timestamp or retention job was changed.


The protected local backup was restored again on PostgreSQL 18. Expansion 016 and
its repetition preserved **31 original tables / 20,961,236 rows** in full. The
subsequent operator rehearsal checked **all 32 expanded-schema tables**, including
other rows in the four allowed-delta tables, and passed conversion/repetition.
The copied target was an existing affiliated supervisor with no owned work and
no outstanding sessions: the exact delta was its `company_id` becoming null and
one new transition event. Its password hash, UUID, creation time and all history
were preserved. Eight consistently derived legacy resources and active-session
revocation are additionally exercised by the permanent populated-fixture tests;
the empty-resource copied target is not presented as that coverage.

Private evidence is under the directory referenced by
`infra/global-supervisor-schema-path.local`, in `step4-conversion-copy-tcp/`:
`verification.json`, `conversion-before.json`, `conversion-after.json` and
`conversion-verification.json`. These contain typed-content digests and the
explicit target/operation/delta, without business row payloads. They are outside
the repositories. The owned disposable copy is removed after verification.
