# Password recovery setup and later rollout

## Password-manager account context

The paired frontend obtains the recovered account from
`POST /auth/password-reset/context`, with the proof only in the JSON body. The
endpoint returns only its email after checking expiry, consumption, invalidation
and credential binding. It shares confirmation's bounded IP/proof quota and
returns `Cache-Control: no-store` and `Referrer-Policy: no-referrer`. Reading the
context does not consume the proof or change an account. No database migration
or additional grants are needed. Deploy this compatible backend before the
frontend that requires context; older email links remain valid.

Implementation and disposable tests do not activate or migrate the existing
local/staging/production stack. The feature defaults to disabled. The future
paired release includes backend, frontend, SQL 017 and the separate mail worker.

## Integration without institutional SMTP

From the backend checkout, with the paired frontend beside it:

```bash
taskset --cpu-list 0-7 .venv/bin/python scripts/test_combined_release.py --suite recovery --output /tmp/elettra-recovery-live-results
```

Use a new output directory for each run. Required images must already be cached;
`--frontend-image` can select an available Nginx-compatible frontend image. This owns PostgreSQL 18 on bounded
tmpfs, MinIO, API, a restricted recovery worker, compiled frontend and pinned
Mailpit. Every published port is an ephemeral loopback port. Database names,
credentials and run/container labels are synthetic and guarded. Mailpit has
no SMTP relay or institutional credentials. Cleanup removes only containers
whose labels match this run. Existing application volumes are never mounted.

The browser runs on desktop/mobile through the actual Nginx/API/SQL/SMTP path.
It recovers both an ordinary account and a null-agency supervisor, reads the
actual captured email, resets via its fragment link, verifies old-session and
old-password rejection, signs in with the new password, rejects link replay,
checks the completion email and anonymous audit, and compares all saved business
rows before/after. An unrelated browser account is preserved. Unknown addresses
receive the same public receipt without a captured message or new account.
Only CAPTCHA provider responses and breach-service I/O are replaced by the
guarded test fixture; those hooks are excluded from the production Docker context.

Run browser suites against a stable tree, with no concurrent Docker lifecycle
operations. Both Vite reloads and Chromium network-change events can invalidate
an otherwise isolated browser run. The harness applies the eight-CPU limit.

## Activation sequence for an existing environment

1. Record deployment digests/commits and take a restorable database backup.
   Test the incremental migration on an isolated restored copy, including typed
   fingerprints of all original columns, sequences and saved simulation/results.
   Do not initialize or reseed an existing database.
2. Deploy the compatible backend with recovery disabled. It accepts the exact
   pre-017 and complete 017 catalogs. Older supervision binaries may reject the
   expanded audit vocabulary: coordinate API, worker and frontend revisions.
3. Apply **only** `db/migrations/017_password_recovery.sql` using the migration
   owner and `psql -X -v ON_ERROR_STOP=1 -f ...`. The transaction has bounded lock
   and statement timeouts. It adds storage and a generation default/trigger;
   existing IDs, passwords, roles/agencies, sessions, history and business values
   remain unchanged. Complete/init SQL files are for empty databases only.
4. Through the environment's existing account/secret provisioning, grant the
   existing API login `elettra_recovery_api`, the separate mail login only
   `elettra_recovery_worker`, and a separate cleanup login only
   `elettra_recovery_maintainer`. Do not make runtime logins table/schema owners
   or grant them elevated roles. The migration creates NOLOGIN groups and does
   not assign real service memberships. The API retains its existing business
   and audit grants; worker/cleanup logins receive none of those broad rights.
5. Configure distinct versioned random AES/HMAC keys through private environment
   or secret storage, the explicit public frontend `/elettra/` URL, and Turnstile.
   Never put secrets in command arguments, committed config or diagnostic output.
   Keep the active versions consistent across API/worker replicas and retain old
   versions while outstanding jobs/links require them. A missing key fails closed.
6. Locally, add `docker-compose.password-recovery.local.yml` to the **owning**
   Compose project only after its migration/grants/settings are ready. Supply the
   explicit worker database URL, enable the `password-recovery` profile and set
   `PASSWORD_RECOVERY_ENABLED=true`. The overlay adds loopback Mailpit UI
   (default port 18025), no host SMTP port and no relay. Use official Turnstile
   local keys. This needs no institutional mailbox or password.
7. In staging/production use the matching mode and an HTTPS public URL.
   For temporary internal staging over HTTP, follow the
   [private deployment configuration](../deploy/README.md#private-configuration).
   Configure `mail.transport=smtp` with verified STARTTLS. The planned
   sender is `elettra@supsi.ch`; IT must supply the approved SMTP endpoint,
   authentication method and sender authorization. Password and OAuth2
   authentication are mutually exclusive. Mailpit/test keys/remote plaintext
   SMTP are rejected outside local mode. Leave recovery disabled until those
   settings are available.
8. Start the restricted worker, enable recovery and verify startup/readiness,
   one authorized recovery flow, completion notification and monitoring. The
   worker validates storage/grants before processing and never migrates data.
9. Run maintenance status and hourly cleanup through the environment's existing
   scheduler. Repeat bounded batches until zero eligible rows; cap each run and
   alert on backlog so unusable recovery data is removed within 24 hours. Monitor
   failed jobs and oldest pending age using `--status`. SMTP acceptance does not
   prove mailbox delivery, and sampled security signals are not exact totals.

To disable recovery, stop accepting requests with the feature flag and stop the
worker. Preserve the expanded schema, account generation trigger, service grants
and existing data. Roll back only to a binary compatible with that catalog;
never drop recovery/business tables, restore an old database over current work,
or remove the generation trigger to roll back application code.

The disabled compatible binary keeps normal login and account changes working
on pre-017 installations. On an expanded installation, the invoker trigger
continues invalidating prior credential generations even while recovery is off,
without giving existing account-changing callers new recovery-table privileges.
