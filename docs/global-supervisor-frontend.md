# Global-supervisor frontend pairing (follow-up step 6)

The paired frontend now supports the global identity and monitoring contracts
from [authentication](global-supervisor-auth.md), [operator provisioning](global-supervisor-provisioning.md)
and [monitoring](global-supervisor-monitoring.md). Both repositories stay on
`codex/captcha-monitoring-supervisor`. Step 6 changed no deployed account/schema;
the later [final regression gate](global-supervisor-verification.md) and
[coordinated local cutover](global-supervisor-cutover.md) record steps 7–8.

Frontend behavior is documented in its
`docs/technical/global-supervisor.md`. Verified canonical null affiliation is
retained only for supervisors, without falling back to stale agency aliases or
cached labels. Ordinary roles still require affiliation. Header/profile display
global scope, omit the account-agency control and skip account-agency lookup.
Profile updates continue to submit name/email or password only.

The frontend clears former affiliation/private caches on session boundaries and
handles reload, credential rotation, cross-tab changes and late responses.
Inspection agency filters remain independent of the account's current scope.
API current-user scope, immutable session/event scope, historical provenance
and `preserved_before_global_scope` use distinct translated labels in English,
Italian, French and German. Saved inputs/results/references remain read-only.

## Integration and data conservation

No backend runtime module, model, schema SQL, grant, registration input or
business storage operation changes in this step. Backend changes are restricted
to the disposable integration fixture/tooling and documentation. The fixture
saves a legacy annual analysis before real operator promotion, then logs in with
a supervisor whose current agency is null. It does not use a fake global agency.

The paired real API/PostgreSQL/MinIO suite now has ten scenarios on desktop and
mobile (20 tests). It additionally verifies global header/settings, no account
agency lookup, all four languages, preserved own annual results and name-only
self-profile changes. It fingerprints every public business/state/provenance
table and verifies all other users and the supervisor's other stored fields
remain unchanged. Only external CAPTCHA/password-provider boundaries are doubled;
permissions, sessions, SQL attribution, auditing and CRUD use real backend code.

API startup uses a bounded 60-second readiness deadline for cold imports, with
container state diagnostics on failure. Owned-container/loopback/run-ID guards,
restricted runtime credentials, cleanup and the eight-CPU limit remain intact.
Native runner/target guard tests passed 17 cases. Production startup is unchanged.

The frontend source/preview suites deterministically mock version and fail any
other unmocked API request locally, protecting the operational backend even if it
is running. Positive ordinary-user test fixtures carry their required synthetic
agency; malformed identity cases remain explicit rejection tests. Run Docker
integration setup/teardown separately from those browser suites to avoid host
network-interface notifications interrupting Chromium imports.

Whole-backup/schema/conversion evidence from earlier steps remains applicable:
migration 016 and existing business storage are untouched. The operating local
installation was still on schema 015 with its affiliated supervisor at the end of
step 6; the step-8 cutover document records the subsequent local state.
Final frontend suite counts and paired commit IDs are recorded in the repositories'
step-6 verification evidence; this commit does not deploy or publish a release.
