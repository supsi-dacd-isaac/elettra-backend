# Supervision retention maintenance

The maintenance CLI implements physical retention on supervision storage. The
updated checkout also requires [expansion 016](global-supervisor-schema.md) at
preflight; its provenance table is SELECT-only and is never pruned. Migration
015 adds durable history floors; no application HTTP maintenance endpoint is exposed. Supervision queries
already enforce the same logical cutoffs before physical deletion runs.

## Policy and credentials

Use the same `ELETTRA_CONFIG_FILE` as the API, with all three policy values
explicit in the shared file, for example:

```yaml
supervision:
  activity_retention_days: 180
  security_retention_days: 30
  ended_session_retention_days: 30
```

The CLI loads that configuration strictly: missing/unreadable files, malformed
JSON/YAML and non-object documents stop the operation. It never falls back to
another configuration after a file error. Its configuration/error output does
not echo parser source lines, SQL, credentials or DSNs.

Inject `SUPERVISION_MAINTENANCE_DATABASE_URL` securely into the process. There is
no fallback to `DATABASE_URL` or operator credentials. A migration owner creates
a separate restricted LOGIN, sets its password through a protected operator
session, and grants it `elettra_audit_maintainer`. Do not add the application
writer or database/schema-owner memberships. Runtime writers cannot perform
maintenance. The CLI also rejects owner/superuser/elevated identities, writer
memberships, missing SELECT/DELETE privileges, DDL privileges, audit/session
insert/update grants and business-table write privileges.

The existing maintenance group has SELECT/DELETE on events and sessions, plus
its pre-existing state/activation grants. This command never changes activation
or any business table. Migration 015 grants UPDATE only on the three history-floor
columns in addition to the group's existing state/activation privileges. Its storage preflight checks the installed schema,
indexes and guards before deleting data.

## Preview and apply

With the dedicated environment supplied by secret management:

```bash
python -m scripts.cleanup_supervision
python -m scripts.cleanup_supervision --apply --batch-size 1000 --max-batches 10
```

The default is a **read-only preview of one bounded batch**. Counts are at most
`batch_size` per source and are not total backlog counts. `more_possible` reports
when more candidates exist. `--apply` commits up to `max_batches` transactions;
each transaction removes at most `batch_size` activity events, security events
and session rows. Sizes are limited to 1–5000 and batch counts to 1–100. A full
last batch conservatively reports `more_possible=true`; another run can confirm
exhaustion. Repeat until it is false when draining a backlog.

Cutoffs use PostgreSQL transaction time. Events are deleted only when their
`occurred_at` is strictly older than the applicable cutoff. Sessions use the
earlier of expiry and termination, and must be terminated or already expired.
Boundary rows remain retained; sessions with a future expiry and no termination
are preserved regardless of creation age. Deleting sessions cannot cascade into
retained audit events. User accounts, agencies, saved runs, resources, results
are unaffected. Installation/activation timestamps stay unchanged; only durable
coverage floors advance in the same transaction as actual deletions.

A transaction-scoped advisory lock allows only one maintenance batch at a time.
A competing run reports `busy=true`, `more_possible=true`, and its acknowledged
counts; it does not claim completion. The DELETE itself acquires row locks;
contended rows are not silently skipped. Lock waits are limited to one second
and each statement to five seconds. Any failure rolls back the current batch.
Previously committed batches remain committed; repeating the operation is safe.
Counts in a success report describe acknowledged transactions only. An error
during commit can be ambiguous, so the CLI reports that earlier work may have
committed and requires inspection/repetition rather than claiming a full rollback.

Success prints one JSON object with mode, policy, batch limits, server timestamp,
counts and backlog/busy flags. It contains no identities or event payloads. Exit
0 means the bounded run was acknowledged (inspect busy/backlog flags); 2 means
invalid options/credentials/policy requirements; 1 means an unacknowledged or
storage/configuration failure. Maintenance summaries stay in operator logs;
this job does not need INSERT permission or create recursive audit events.

## Honest coverage after policy changes and restore

Physical deletion and its per-source coverage floor commit atomically. Floors
advance monotonically only when rows were actually deleted; preview, empty runs
and rolled-back batches cannot advance them. If retention is later increased,
removed rows do not reappear and the API does not expand its completeness claim
before the persisted floor. Surviving older rows may still be returned as partial
history; saved business records keep their separate current-record coverage.

Coordinate policy changes across all API replicas and the maintenance job. When
shortening retention, deploy/verify the API policy first, then run maintenance
with the same explicit values. A restored backup may have lost observations
between backup and restore. The owner-only restore procedure advances all floors
to the restore boundary while revoking restored sessions; it never resets the
original installation/activation history.

## Periodic execution

The optional files in `ops/systemd/` provide an hourly timer, randomized by up
to ten minutes, and a hardened five-minute oneshot service. They are templates
for a source/virtualenv installation at `/opt/elettra/backend`; adjust that prefix
if necessary. Create the dedicated OS account `elettra-maintenance`, install the
locked virtualenv and make the code readable to that account. Its working/state
directory is separate from the application checkout so no checkout `.env` is
loaded. The shared non-secret configuration carries the retention policy;
JWT/CAPTCHA/application credentials do not belong in the maintenance env file.

Populate `/etc/elettra/supervision-cleanup.env` from
`ops/supervision-cleanup.env.example` through secret management with mode 0600.
Verify the preview policy against the API's supervision metadata before applying.
At the later authorized deployment, install the service/timer, run a preview,
then enable the timer. Inspect `systemctl list-timers`, `systemctl status` and
`journalctl -u elettra-supervision-cleanup.service`; a successful exit with
`more_possible=true` means the bounded backlog still needs work. Monitor failed
runs and stale successful execution through the deployment's existing monitoring.
Neither adding these files nor running repository tests enables a host timer.

For this repository's Compose project, combine `docker-compose.external.yml`
(or the local base), `docker-compose.turnstile.yml` and
`docker-compose.supervision.yml`. The supervision overlay requires the JWT,
audit and restricted runtime database settings for app, and keeps the maintenance
DSN out of app's environment. Its optional `supervision-maintenance` profile uses
the same backend image with only maintenance settings and a read-only shared
configuration mount. It runs the preview by default; pass `--apply` explicitly
for a scheduled apply task. An unused maintenance profile does not require its
DSN; an attempted job with an empty DSN fails before connecting. No API dependency
or restart policy is attached to the one-off job.

A Docker deployment can schedule a separate one-off task using the **same
immutable backend image** as the API. Supply only the maintenance env file, mount
the shared configuration read-only, use the verified deployment network and
start the CLI directly instead of Uvicorn, for example after substituting the
reviewed image/network variables:

```bash
docker run --rm --pull=never --cpus=1 --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --tmpfs /tmp \
  --network "$release_network" \
  --env-file /etc/elettra/supervision-cleanup.env \
  --mount type=bind,src=/etc/elettra/elettra-config.yaml,dst=/run/elettra-policy.yaml,readonly \
  -e ELETTRA_CONFIG_FILE=/run/elettra-policy.yaml -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python "$release_backend_image" \
  -m scripts.cleanup_supervision --apply --batch-size 1000 --max-batches 10
```

This is an operator deployment recipe, not a command executed by the test runner.
Do not attach this identity to a long-running application service. Backup copies
have their own lifecycle; SQL pruning does not erase existing backups. After a
restore, retained-query cutoffs still apply and maintenance can prune restored
expired rows before traffic is reopened. See the paired rollout/restore runbook.

## Verification

`bash scripts/test_supervision_schema.sh --cleanup` runs the fixed regressions
against an explicitly disposable PostgreSQL instance. Use
`SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine` for the CI major version.
Cases cover exact cutoffs, both categories, custom shared policy, old-but-valid
sessions, earlier expiry/termination, preserved business/state/history, bounded
preview/apply, backlog drain/idempotency, real CLI credentials, concurrent runs,
lock deadlines, batch rollback, partial committed progress, credential privilege
separation and sanitized/strict configuration failures. The same regressions
are collected by the complete backend suite.

### Results recorded on 2026-11-29

The complete backend suite with migration 015 and the updated application passed
on disposable PostgreSQL 18: **1927 passed, 74 skipped, five deprecation
warnings**. Skips require optional external scientific/provider configuration.
The dedicated maintenance/schema regressions passed on both PostgreSQL 16 and
18: **105 passed on each major version**. The compiled frontend with the updated
real API and restricted PostgreSQL/MinIO stack passed **18 desktop/mobile
integration cases**.

After the final packaging changes, the context/Compose regressions passed
separately (**6 passed**), and frontend guide/changelog checks passed (**18
passed**). An offline synthetic Docker context/export probe included all 14
expected runtime/operational files and excluded all 10 unlisted configuration,
environment and development canaries. Explicit child exclusions also correct
the existing allow-list's parent-directory inclusion behavior. No real local
configuration or secrets were used in that probe. Compose rendering used only
synthetic environment values; systemd unit verification and native-image probe
syntax checks also passed.

These checks do not build/publish the actual native release images, enable a
timer, migrate an existing database or verify real CAPTCHA/provider credentials.
The later release pipeline must run the native image gates and the deployment
must complete the paired rollout checklist before accepting traffic.
