# Global-supervisor monitoring (follow-up step 5)

This implements the monitoring/read side of the
[agency-independent supervisor contract](global-supervisor-contract.md) on
`codex/captcha-monitoring-supervisor`, after [operator provisioning](global-supervisor-provisioning.md).
The thirteen existing supervisor-only GET routes remain unchanged. This step
applies no migration, converts no deployed account and restarts no serving app.
[Frontend identity/cache/presentation](global-supervisor-frontend.md) is implemented
in step 6. See the [final regression gate](global-supervisor-verification.md) and
[coordinated local cutover](global-supervisor-cutover.md) for later verification
and operational status.

## Identities and immutable snapshots

Users use an outer agency join, so global supervisors remain present in lists,
search, pagination, detail and counts. Nullable response agency fields are valid
only for a supervisor with a complete null pair. Ordinary identities still need
a valid, named agency; malformed identity output fails closed with a redacted
503. Current user agency filtering remains `users.company_id = agency_id`.
No missing affiliation becomes a wildcard, invented GTFS agency or ordinary role.

Additive v1 response fields distinguish each context:

| Response | Field | Meaning |
| --- | --- | --- |
| User | `agency_scope` | `agency` or `global`, using the current verified identity |
| Session | `role_at_login` | Immutable stored role, including null for legacy sessions |
| Session | `agency_scope_at_login` | `agency` for complete legacy/ordinary snapshots, `global` for the explicit supervisor/null snapshot |
| Event | `actor_agency_scope` | `agency`, `global`, `unknown` or `not_applicable` for system/anonymous actors |
| Overview distribution | `agency_scope` | Separate `agency`, `global` and `unknown` buckets |

Session responses accept the schema-016 combinations only. They do not infer a
past role from the account's current role. A legacy agency session remains agency
attributed after conversion, and a global login remains global after demotion.
An incomplete or invalid role/agency snapshot cannot be presented as global.
Event actor scope uses the recorded actor kind/role/agency snapshot, independently
of the inspected resource agency; it never joins the current account to rewrite
historical scope. Existing event content is not backfilled or modified.

## Counts and filters

Overview current users and active people include global supervisors. Multiple
valid devices for the same person contribute once to current activity. Activity
uses current affiliation; sessions use login-time agency; successful logins use
the event's immutable login context; submissions and saved work use their actual
resource context. Historical date selection does not redefine current presence.

A known global user/login and unknown legacy work/history can both have null
agency IDs. Distribution keys include scope as well as UUID, so those two buckets
never merge. A system/legacy login owned by today's supervisor remains unknown
when its own snapshot does not establish global scope. Work with missing agency
evidence remains unknown, even when its current owner is global. No GTFS agency
is created for either bucket, and `/agencies` continues to list real agencies.

A real `agency_id` filter excludes global/unknown contexts. It still includes
historical sessions and work recorded for that agency, even when their owner now
has no affiliation. User/detail selection works for global identities as well.
Event `actor_user_id`/`actor_agency_id` filters keep their actor meaning, while
`user_id` selects the recorded owner and `agency_id` the resource. A global
supervisor reading agency-owned work therefore has null actor agency and the
real resource agency. Pagination and total queries share the existing repeatable
read snapshot, with unchanged ordering, page sizes, retention and coverage floors.

## Preserved saved-work attribution

All saved-work lists, details, agency work counts and overview run totals use the
same read-only resolver with this precedence:

1. A real immutable creation snapshot: `agency_context_source = recorded`.
2. Operator-captured per-resource provenance:
   `agency_context_source = preserved_before_global_scope`.
3. Conservative consistent current evidence: `derived_current`.
4. Missing/conflicting evidence without either historical source: `unknown`.

`preserved_before_global_scope` is also an accepted work-list filter. Existing
filter values remain accepted. The new source is never labelled current or
creation-time knowledge. For provenance, ID/name come from the immutable stored
row, without requiring a surviving GTFS agency or user. Names survive agency
renames. A recorded creation snapshot always wins over provenance, including
inconsistent imported/operator-created evidence; integrity warnings stay visible.

Work responses add nullable `agency_provenance`, containing only captured owner
UUID, agency UUID/name, operation UUID, capture timestamp and the fixed
`owner_affiliation_before_global_scope` basis. Current resolved ownership is not
replaced by the captured owner. A known different current owner produces an
explicit `provenance_owner_mismatch` warning; conflicting/invalid ownership keeps
its existing warnings. Deleted user references remain unavailable references,
while saved analysis/results and historical agency evidence stay readable.

The capture workflow explicitly requests the original current-evidence resolver,
without consuming preserved presentation. This keeps provisioning, conversion,
ambiguity rejection and demotion/re-promotion behavior from step 4 unchanged.
Existing provenance is immutable and is never recreated/overwritten by reads.
No missing provenance is guessed from transition events or today's role.

## Data preservation and permission boundaries

No migration, initializer, ORM table definition, constraint, grant, ownership
helper, registration input, business payload or existing audit/session snapshot
changes in this step. In particular, existing run owner NOT NULL and foreign-key
behavior remain intact; tests do not weaken them to invent deletion scenarios.
Ordinary work APIs retain their original authorization, storage and result
formats. No computation, repair, data download or business handler is invoked.

Reader queries remain in `REPEATABLE READ, READ ONLY` transactions with a
five-second statement timeout. Malformed typed output, SQL failures or audit
failure withhold private data with a redacted 503. Details append their existing
single audited-read event after releasing the snapshot; lists/overview do not
create read events. Normal authenticated session presence may advance. These are
the only intentional writes, and they are exercised only on disposable DBs here.

Permanent PostgreSQL tests compare full typed contents of every table in the
isolated database, including an extra schema, bytea/JSON, a sequence and large
objects. Existing history rows are compared exactly. Only new detail-read events
and the inspecting session's permitted presence timestamp are allowed to differ.
The tests also compare saved inputs/results/related data/references before and
after a real operator conversion across eight derived legacy resources, and
check the separately recorded prediction snapshot stays authoritative.

The whole-backup restoration/conversion proof from steps 2/4 remains applicable:
SQL 016 and business storage/DML are unchanged. That proof checked the protected
local backup's 31 original tables / 20,961,236 rows and all 32 expanded tables,
with the exact reviewed conversion delta. This step does not claim a new full
backup rehearsal, a live conversion, or completed global frontend integration.
The later release/cutover gates still require the complete compatible pair.

## Verification

```bash
bash scripts/test_supervision_schema.sh --global-api
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine \
  bash scripts/test_supervision_schema.sh --global-api
```

This fixed mode includes the global API/DTO tests, the original API/privacy tests,
the schema/preflight checks and the populated operator-preservation regressions.
The original API fixture still represents an expansion-era affiliated actor; the
new fixture converts that actor through the real operator service and signs in
again. SQL auth, sessions, permissions, filters and audit are real. Only external
CAPTCHA/password-provider boundaries are doubled.

The complete isolated backend suite passed **2197 tests, 74 skipped, five
warnings**. Skips require explicitly configured private datasets/models or provider
credentials and are not scientific stubs.

The dedicated mode passed **178 tests on PostgreSQL 18 and 178 on PostgreSQL
16**, with one dependency deprecation warning per run. The compiled frontend
baseline with real API/PostgreSQL/MinIO passed **18 desktop/mobile tests**. That
baseline retains an expansion-era affiliated supervisor; the new permanent API
suite covers actual global identities and preserved attribution. Full global UI
presentation remains step 6. Intentional audit-failure/retry scenarios produced
the expected 503/recovery; there were no unmocked requests or proxy connection
failures.

Evidence is retained in ignored frontend paths:
`logs/global-supervisor-step5-pg18-complete.log`,
`logs/global-supervisor-step5-pg16-complete.log`,
`logs/global-supervisor-step5-backend-20261129/`, and
`logs/global-supervisor-step5-live-20261129/`.
The local backend/frontend health endpoints remained healthy; the deployed schema
remained 015 and the real supervisor remained affiliated. No deployment or
maintenance job was changed.
