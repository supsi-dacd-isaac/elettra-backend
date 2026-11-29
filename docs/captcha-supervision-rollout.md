# Paired CAPTCHA / supervision release runbook

The accepted [agency-independent follow-up](global-supervisor-contract.md)
is a required part of the planned combined release. Steps 1–6 define the contract,
prepare [storage 016](global-supervisor-schema.md) and support
[global authentication/audit](global-supervisor-auth.md), and implement
[operator provisioning](global-supervisor-provisioning.md) and
[global monitoring](global-supervisor-monitoring.md), with the
[paired frontend](global-supervisor-frontend.md). The
[final regression/data gate](global-supervisor-verification.md) and
[coordinated local cutover](global-supervisor-cutover.md) are complete. Staging,
production and release publication remain pending.
The activation procedure below describes the original agency-affiliated baseline.
For the global-supervisor follow-up, use the step-8 runbook instead; preserve an
existing activation boundary and do not reactivate or rotate keys.

Implementation points 1–11 prepare one release containing both features.
Version selection, tagging, image publication, staging and production are later,
separate release operations. This document prepares those operations; no
existing deployment, account, activation, timer or database is changed by it.

## Prepare the reviewed release

Refresh both remotes/tags and inspect the latest releases before choosing the
versions. Record the exact backend/frontend commits, compatible version pair,
CI results, immutable published image digests, database major version and owning
Compose project/service/network for each target. Stable versions must satisfy
the repository's release-channel/ancestry checks. Preserve currently deployed
digests and configuration for rollback. Do not infer the running deployment from
a local branch or recreate services through an unrelated Compose project.

Use the [combined checks](combined-release-checks.md), the maintenance regressions
and the production container/build gates. Routine tests deliberately exclude
unconfigured private GTFS/model/VECTO/provider integrations: exercise the actual
configured elevation/model/weather and CAPTCHA hostname/key contracts in staging.
Do not enable the one-off long-fleet diagnostics as routine release checks.

Take and verify a database backup before cutover. Use protected operator service
credentials, for example `PGSERVICE=elettra-release-owner pg_dump --format=custom
--file=...` and `pg_restore --list ...`; rehearse restoration on a separate DB.
Record UTC time, schema revision, configuration/policy and matching image digests.
Never put DSNs/passwords in command arguments, repository files or release notes.

## Database and identities

Apply incremental `012_auth_attempt_counters.sql`, `013_supervision_schema.sql`,
`014_simulation_audit_operation.sql` and `015_supervision_history_floors.sql` as
the migration owner. Existing installations
must not run the destructive schema-init script. Migration 015 preserves history/activation and adds
monotonic coverage floors; no historical events or owners are backfilled. Preserve unknown historical ownership,
agency context and timestamps; absence of history before activation is not proof
that no work occurred.

Create a restricted application LOGIN belonging to `elettra_audit_writer`, with
necessary business-table CRUD and sequence grants, but no database/schema
ownership, DDL, audit update/delete or maintenance membership. The migration
already supplies event/session/state grants through the writer group. When
assigning business grants, explicitly exclude `audit_events`, `auth_sessions`
and `supervision_state`, plus `supervision_agency_provenance` after expansion 016;
do not use an unqualified ALL TABLES write grant. The
new application preflight rejects an owner/superuser or unsafe audit grants.

Create a different LOGIN belonging to `elettra_audit_maintainer` for the retention
job. Keep operator credentials separate from both. Set passwords through a
protected operator session/secret manager, not SQL committed to the repository.
Use [maintenance setup](supervision-maintenance.md) and compare its preview policy
to the API's reported retention. Put all three retention values explicitly in
the shared configuration file so process-local defaults cannot drift.

Configure the JWT key, a distinct versioned audit HMAC key, database credentials,
CORS/proxy rules, MinIO/model/elevation releases and CAPTCHA credentials. Real
staging/production use their own Turnstile mode, matching site/secret keys and
allowed hostnames; official local test keys stay confined to local test stacks.
Only public site/runtime settings are published in frontend assets.

## Cut over the compatible pair

1. Start a maintenance window and stop traffic and **all old backend replicas
   and relevant workers**, including the maintenance schedule during a restore. Revisions that ignore session revocation must not run
   alongside the new authentication code.
2. Complete backup/migrations and verify runtime/maintenance privilege separation.
   Prepare the matching frontend image and its same-origin API proxy/runtime keys.
3. With explicit `SUPERVISION_OPERATOR_DATABASE_URL`, run
   `python -m scripts.activate_session_auth`. It sets activation once and preserves
   it on repeats. Do not reset it for rollback. Existing JWTs without bound session
   IDs stop working; users must reload the frontend and sign in again.
4. Start the new backend with its restricted runtime identity and both the
   Turnstile and supervision Compose overlays (or equivalent verified settings). Verify `/health`,
   `/api/v1/version` and authenticated administrator `/api/v1/readiness`, including
   schema, session activation, audit storage and configured scientific artifacts.
   The nginx frontend `/health` is frontend liveness, not backend readiness.
5. Make the compatible frontend available and verify the displayed version pair,
   cache/runtime settings and HTTPS/CAPTCHA behavior. Require old open tabs to reload.
6. Provision a reviewed existing, valid agency-affiliated user with the operator
   command `python -m scripts.manage_supervisor --user-id ... --role supervisor
   --reason 'Reviewed oversight'`. There is no public promotion endpoint or default
   supervisor/password. Verify that ordinary administrators cannot grant this role.
7. Perform staged smoke checks with dedicated test accounts/data: registration
   and conditional CAPTCHA login; concurrent devices; logout replay; credential
   changes requiring login; supervisor cross-agency lists/details and filters;
   unknown/deleted saved references; owner/agency/session audit attribution. Verify
   direct supervisor CRUD/calculation refusal and unchanged business rows during
   inspection. Do not use another user's saved work as a mutation smoke test.
8. Run the maintenance preview under its own identity, compare policy, apply the
   bounded job and install/enable the reviewed schedule for that environment.
   Check its JSON counts, backlog flags, successful execution and failure alerts.
9. Reopen traffic only after the coherent pair and these gates pass. Repeat the
   same staged procedure for production using its own digests/configuration.

## Rollback and restore

Prefer a previously verified **session-aware, supervisor-safe, migration-015-compatible pair**. An older
backend that ignores session IDs/revocation or treats an unknown role as a writer
is not a transparent rollback. Keep traffic stopped while establishing a safe
pair and configuration. Never reopen with mixed backend workers.

A restored database can resurrect sessions that were revoked after the backup.
Before serving it, correct clock/configuration, rotate the JWT signing key across
all replicas and revoke restored active rows with the audited operator script:

```bash
PGSERVICE=elettra-release-owner psql -v ON_ERROR_STOP=1 \
  --command "SET elettra.restore_ack='revoke-restored-sessions';" \
  --file ops/revoke_restored_sessions.sql
```

This requires the migration owner and explicit acknowledgement. It updates at
most 1000 not-yet-ended sessions and inserts matching `auth.session_revoked`
events in the same transaction. Each report includes an operation ID, count and
conservative `more_possible` flag. Repeat until false before reopening traffic.
It also advances all durable coverage floors to the restore boundary, so missing
post-backup observations cannot be described as complete history. It refuses
application identities. Repetition does not duplicate revocation events; audit
failure rolls back both revocation and coverage changes in the current batch. This emergency procedure
is separate from ordinary retention, which never revokes valid sessions.

If emergency recovery must use a pre-feature backend, keep supervision disabled
and remove supervisor assignments through the audited operator command before
serving that version. Rotate keys/revoke restored sessions as above and explicitly
review the older authentication limitations. A forward fix or compatible pair is
preferred. Preserve activation/immutable agency context and audit records; do not
undo migrations by rewriting business data or reset activation to bypass checks.

After restore, run bounded retention cleanup with the restored policy and verify
coverage, schema, user/role permissions, real login and audit health before opening
traffic. Keep backups themselves under the deployment's documented retention and
access controls. Keep rollback records tied to actual digests and UTC timestamps.

No restore, demotion, revocation, key rotation or release operation was executed
on an existing deployment during implementation.

Runtime image builds explicitly include the three operator CLIs, incremental
migrations 012–015 and the restore SQL. The native image release gate checks
those files and executes each CLI's `--help` without credentials before accepting
the image digest. General development/test scripts and environment files remain
outside the image context. Docker/Compose rendering checks use synthetic values
and do not start or recreate a deployment.
