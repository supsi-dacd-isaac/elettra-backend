# Personal workspace removal

## Status and scope

This document defines the agreed follow-up to personal workspace creation and
selection. Step 1 records the target behavior. The running API currently supports
listing, addition and preference updates. Removal will be implemented in the
remaining steps below.

An ordinary account may remove any of its empty personal workspaces, including
the first company selected at registration. At least one company must remain
associated with that account. Removal affects the owner's personal workspace.
The agency catalogue and other accounts' workspaces retain their identities.

## Eligibility

The backend decides eligibility from authoritative database state. UI availability
is advisory and must be checked again when a removal request is submitted.

| Condition | Required behavior |
| --- | --- |
| The workspace belongs to the authenticated account | Continue the checks |
| The workspace is foreign or absent | Return the existing generic not-found response |
| It is the account's last workspace | Block removal |
| It contains personal resources or historical resource assignments | Block removal |
| Accepted or running background work still depends on it | Block removal |
| All checks pass | Remove it atomically with the account and preference updates |

Resource checks cover personal bus models, buses, custom stops and depots,
shifts and their structures, auxiliary trips and private GTFS stops, prediction
and optimization runs, annual analyses and weather revisions. Include dependent
records and artifacts whose lifetime is tied to those resources.

Evaluate both explicit workspace stamps and historical resource links, including
the historical reader assignments and compatibility exceptions accepted during
migration. Visibility filters or an empty frontend list alone cannot establish
that a workspace is empty. The common reference catalogue remains available to
all authorized readers.

Queued and running simulation, elevation and related work must participate in
the checks. Cleanup still pending for deleted resources must finish before
removal. During implementation, distinguish pending work from terminal technical
history so completed maintenance records do not permanently prevent removal.
Retain historical evidence according to its existing retention rules.

## Replacement company

Compute the surviving workspaces inside the removal transaction. Choose the
saved preferred workspace when it survives. Otherwise choose the first survivor
in company-name order, using the same ordering as the workspace list and the
workspace UUID as a stable tie-breaker.

When the removed workspace supplies the account's current reference through
users.company_id, replace that reference with the selected survivor's agency.
A surviving account reference remains valid. When the saved preference points
to the removed workspace, replace it with the selected survivor. A surviving
preference retains its value. Successful removal returns authoritative remaining
workspace and account context for the frontend.

Registration provenance, work-agency snapshots, audit events and recorded login
history retain their original meaning. Re-adding a removed agency creates a new
empty personal workspace with a new workspace identity.

## Atomicity and authorization

The removal operation must serialize conflicting mutations for the same owner.
Two requests removing different workspaces must preserve the minimum of one.
Resource creation, job acceptance and removal must share a proven locking or
integrity protocol so a successful emptiness check remains valid through commit.

The transaction must cover eligibility, account reference replacement, preference
replacement and removal. Failure rolls back the entire operation. Retrying or
repeating a completed removal must leave the surviving account state consistent.
Database constraints and restricted runtime grants must enforce the operation.
Existing cascading deletion of historical mapping rows requires explicit review
before granting removal capability.

Account roles retain their permissions. Legacy administrator authority currently
depends on users.company_id. Steps 2 and 3 must separate that authority from a
replaceable account reference before enabling removal for those accounts. Choosing
a replacement company must preserve the existing administrative scope.

The current account reference also participates in session and credential-binding
logic. Implementation must audit login, active sessions, password recovery,
email changes, invitations and already queued mail before changing it. Define
the compatible binding transition and regression coverage in steps 2 and 3.
Preserve accepted proof ownership and expiry, authenticated account identity,
and the authority of existing sessions. Audit and login snapshots keep their
recorded agency. Account reference replacement must not grant new privileges.

## API and frontend behavior

Add an authenticated removal operation to the workspace API in step 3. A blocked
operation returns a conflict with stable reason codes for the last workspace,
existing personal resources and pending work. Expose only the authenticated
owner's eligibility information. A dependency race produces a readable conflict
and a refreshed eligibility state.

The company list shows a Remove action and explains any blocking reason.
Confirmation names the company. The first company follows the same rules as
later additions. Translate the controls and feedback into the four UI languages.

When the active workspace is removed, the frontend opens the server-validated
replacement and refreshes the account identity. Preserve the active workspace
when it survives. Reconcile the selector, saved preference and workspace caches.

Other tabs may still hold the removed workspace ID. Their next use must validate
ownership again and offer a surviving company. Cross-tab notification can refresh
the list earlier, while server validation remains authoritative. Pending responses
and unsaved drafts must retain their original workspace identity. Ordinary
navigation never turns missing workspace context into a broader data view.

## Implementation commits

| Step | Repository | Deliverable |
| --- | --- | --- |
| 1 | Both | Agreed removal rules, replacement selection, lifecycle implications and verification plan |
| 2 | Backend | Additive database migration, restricted operation, account-reference and binding transition protections, concurrent mutation coverage |
| 3 | Backend | Removal API, authoritative eligibility, atomic replacement, reason codes and dedicated API/session regressions |
| 4 | Frontend | Remove action, named confirmation, blocking reasons, refreshed list and selector, targeted tests |
| 5 | Both | Active-workspace recovery, refreshed identity, other-tab handling and stale-response regressions |
| 6 | Both | Integrated checks, user guide and affected README updates, complete suites and local stack update |

## Step 2 storage implementation

Migration 027 prepares the removal functions and the restricted
elettra_workspace_remover group. Apply it after the account/workspace cutover
through migrations 023, 024 and 025. The account-reference foreign key is deferred so coordinated
registration creates the user and its first workspace in one transaction.
Removing the last referenced workspace fails at database commit.

The private workspace_account_security table records the security agency,
current account reference, original name-scope agency and number of automatic
reference replacements. The existing recovery-generation trigger continues to
record account edits. The ws_account_security function returns the security
agency and the recovery generation corrected for automatic replacements.
This preserves the version 1 binding inputs for already accepted proofs.
Explicit password, email, role and authority edits keep their invalidation effect.
Bus/model name scopes continue to use the original name-scope agency.

The removal function locks the account and target workspace, checks blockers,
chooses the surviving preference or catalogue-ordered fallback and updates the
reference and preference before deletion. Runtime roles retain their table-level
restrictions. Historical mapping checks precede any cascading mapping deletion.

The cleanup outbox keeps its durable queue design without foreign keys.
An insert/retry trigger locks the referenced workspace while pending work is
accepted. A partial index supports the pending-work check. Terminal cleanup
history can retain the removed workspace ID.

The new group receives function execution privileges and schema usage.
Membership is an explicit deployment action after step 3 integrates the API,
security snapshots, administrator scope and mail workers. Grant snapshot reads
to mail roles separately from removal capability. Step 2 exercises the storage
functions on disposable databases. API exposure and application use of the
security snapshot are implemented in step 3.

Run the dedicated storage checks with the following commands.

```sh
taskset -c 0-7 bash scripts/test_supervision_schema.sh --workspace-removal
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine taskset -c 0-7 bash scripts/test_supervision_schema.sh --workspace-removal
```

## Acceptance and local verification

Cover removal of an empty secondary workspace and an empty first workspace,
attempts to remove the last workspace, each resource family, migrated historical
links, pending jobs, cleanup completion, foreign IDs, retries, transactional
rollback and simultaneous removal/resource creation.

Also cover surviving and removed preferences, active and inactive removal,
multiple tabs, late responses, drafts, login and accepted recovery/email proofs
after reference replacement, legacy administrator authority and global
supervision boundaries. Re-addition must produce a fresh empty workspace.

Run focused tests with each functional commit. Run the complete relevant suites
and PostgreSQL compatibility gates during step 6. Local processes and children
use at most eight logical CPUs. Step 1 validates documentation consistency and
links. The implementation sequence is local work.
