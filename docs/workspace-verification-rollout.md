# Deploying personal workspaces and email verification

One email identifies one account. Selecting an agency opens that account's private
workspace for the agency. Users who select the same agency retain separate data.
Existing users sign in with their usual credentials and find their attributable
work in the workspace for their original company.

## Rehearsal and cutover

1. Identify matching frontend and backend revisions, the active schema, API and
   worker principals, and the previous application images. Back up the database
   and object storage together. Rehearse the procedure on an isolated restored
   copy, including a session, saved work and pending mail. Retain the original
   backup and private assessment report.
2. Run the read-only assessment with a privately supplied
   `WORKSPACE_PREFLIGHT_DATABASE_URL`. Review owners, unresolved references, and
   data that were accessible historically. Freeze writers for the final pass,
   including API replicas, simulations, elevation and mail workers. Allow active
   jobs to finish or record their durable IDs for resumption. With the previous
   API's database credentials in `WORKSPACE_VISIBILITY_DATABASE_URL`, capture
   the identifiers visible to each ordinary account while writers are stopped:
   `python -m scripts.workspace_visibility --capture /var/tmp/elettra-visibility.json`.
   Use the new checkout's script and a new private file outside Git.
   [Preflight and evidence](workspace-preflight.md)
3. Apply missing versioned migrations in order as the migration owner. Verify
   the existing supervision/session schema and activation, then apply 017–020
   as needed. With 020 installed, set `WORKSPACE_BACKFILL_DATABASE_URL` privately.
   Run `python -m scripts.workspace_backfill` for the preview, then
   `python -m scripts.workspace_backfill --apply`. Repeat the preview and
   reconcile the counts against the preflight. Complete 021 and 022. Confirm
   each ordinary account has its original workspace. Preserve the journal,
   original IDs, stored results and object references.
   [Population and historical exceptions](workspace-backfill.md) · [Scoped resources](workspace-runtime.md)
4. Run `db/migrations/023_workspace_account_transition.sql` with writers still
   stopped. The transaction checks the original workspaces and recorded email
   evidence, snapshots remaining pre-transition accounts as legacy and protects
   the original agency reference against cascading deletion. A failed check
   rolls back the transaction. Resolve the reported discrepancy on the restored
   copy before attempting cutover again. Apply
   `db/migrations/024_workspace_historical_access.sql` before admitting any
   workspace writes. It resolves the unique historical reader using the original
   API rules and binds each readable record to that user's initial workspace.
   The migration preserves the v1 journal and business payloads. Its first run
   requires a single-company snapshot; a completed migration can be rerun.
   Apply `db/migrations/025_workspace_elevation_outbox.sql` before restarting the
   elevation worker. The cleanup queue retains its workspace stamp and can outlive
   the deleted trip or workspace. The API and worker both check the queue schema.
   Apply `db/migrations/026_gtfs_trips_route_index.sql` during this maintenance
   window. It indexes trips by route so the vehicle-block list can resolve GTFS
   editions using the active agency’s routes.
5. The restricted API login needs its normal application grants,
   `elettra_workspace_api` and `elettra_verification_api`. Give the separate
   mail worker `elettra_verification_worker` and maintenance login
   `elettra_verification_maintainer`. Keep recovery principals and keyrings
   separate. Using the restricted production-equivalent API login on the
   migrated copy, run `python -m scripts.workspace_visibility --compare /var/tmp/elettra-visibility.json`
   against the same frozen data. The command compares per-account counts and
   SHA-256 digests of sorted record IDs across fleet, operational data, simulations,
   annual analyses, revisions and individual trip results. Differences return
   a failing exit status, including a change of IDs with equal counts.
   Enable backend `personal_workspaces_enabled: true` and frontend
   `PERSONAL_WORKSPACES_ENABLED=true` together. Vite development uses
   `VITE_PERSONAL_WORKSPACES_ENABLED=true`.
6. Configure `EMAIL_VERIFICATION_ENABLED=true`, matching verification and
   Turnstile modes, the canonical frontend URL ending in `/elettra/`, and
   environment-specific mail and encryption settings. Start the API and worker
   from the same backend revision. Use `python -m scripts.email_verification_worker`
   for delivery. Start with request acceptance paused if needed, then set
   `EMAIL_VERIFICATION_ACCEPT_REQUESTS=true` and roll the API replicas together.
   [Private mail and worker settings](email-verification-mail.md)
7. Check backend readiness, the three availability flags at
   `GET /auth/email-verification/config` and worker status. Verify a legacy
   user's original inventory, two tabs selecting different companies, and a
   second account at the same company. Complete one approved synthetic signup
   through the inbox, sign in and switch company. Confirm that posted work
   finishes in its originating workspace. Review aggregate queue counts.

The backfill can record a historical bus referring to another owner's model.
Its original owner can still inspect the bus in the original workspace. The
other owner's model keeps its existing permissions. Unassigned records retain
their data and assessment evidence for private operator review. Compare these
counts explicitly before exposing scoped reads.

## Local, staging and production

Local mail uses a non-relaying Mailpit instance. The isolated
`bash scripts/test_verification_stack.sh` exercise uses synthetic recipients, the
compiled frontend and a separate disposable database. Set
`SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine` to repeat on PostgreSQL 16.

For staging and production supply separate Turnstile widgets, the public frontend
sitekey, backend secret and allowed hostnames. Both browser and API need outbound
HTTPS to Cloudflare. An internal staging frontend can remain internal. Configure
an HTTPS URL accessible to the intended recipients, including any VPN
requirement. Internal staging can temporarily opt in to its exact HTTP URL
using the [private deployment configuration](../deploy/README.md#private-configuration).
Use certificate-verified SMTP with the authorized sender and credentials from
private deployment configuration. Supply DSNs, SMTP authentication, private
sender settings and versioned encryption/binding keys through that environment's
secret store. Only public sitekey, mode and workspace switch belong in frontend
runtime configuration.

## Pausing and rolling back

Set `EMAIL_VERIFICATION_ACCEPT_REQUESTS=false` to pause new registrations,
resends, invitations and address changes. Keep verification enabled, its worker
running and its keys available so existing links can be confirmed until their
original expiration. Registration links last 24 hours. Password-reset links use
their original 15-minute deadline and independent worker. Selecting another
workspace preserves both kinds of links.

After multi-company work begins, restore service only with a version that
understands the workspace identifier, final schema and live proof formats.
Retain the schema, rows, journal, encrypted queues and old key versions.
A user-only backend would combine the same owner's data from different companies.
If a compatible image is unavailable, hold writes and keep the service in
maintenance while restoring a compatible version. A database restore affects
work accepted after the backup and requires a separate reconciliation decision.
