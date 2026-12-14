# Password recovery mail service

The [storage foundations](password-recovery-storage.md) now have typed opt-in
configuration, fixed-size AES-GCM envelopes, HMAC credential binding, four-language
text/HTML email templates and a separate persistent worker. The public request and confirmation APIs use this persistent delivery queue. No existing deployment is
enabled or migrated by this change.

Recovery defaults to disabled. The API's existing login and supervision still
work on schema 016 without any mail credentials. When enabled, startup/readiness
require schema 017 and the API's restricted recovery grants. The worker requires
its own explicit restricted database URL; it never falls back to API credentials.

## Configuration

The same typed `password_recovery` YAML section or these environment variables
configure API and worker:

| Variable | Meaning |
| --- | --- |
| `PASSWORD_RECOVERY_ENABLED` | Explicit opt-in, default false. |
| `PASSWORD_RECOVERY_MODE` | `local`, `staging` or `production`. |
| `PASSWORD_RECOVERY_PUBLIC_BASE_URL` | Explicit frontend URL ending `/elettra/`. Development supports loopback HTTP. Staging defaults to HTTPS and can opt in to one exact HTTP URL through the [private deployment configuration](../deploy/README.md#private-configuration). Production requires HTTPS. |
| `PASSWORD_RECOVERY_ENCRYPTION_KEYS` | JSON object of version identifiers to base64-encoded 32-byte random AES keys. Secret; excluded from dumps/repr. |
| `PASSWORD_RECOVERY_BINDING_KEYS` | Separate versioned 32-byte random HMAC keys, same encoding/privacy. |
| `PASSWORD_RECOVERY_ACTIVE_ENCRYPTION_KEY` / `PASSWORD_RECOVERY_ACTIVE_BINDING_KEY` | Existing key versions used for new payloads/bindings; keep old versions until outstanding links/jobs expire. |
| `RECOVERY_MAIL_TRANSPORT` | `mailpit` locally; `smtp` in staging/production. |
| `RECOVERY_SMTP_HOST`, `RECOVERY_SMTP_PORT`, `RECOVERY_SMTP_TLS` | Mailpit service/1025/`none` locally; approved server with `starttls` or `implicit` outside local mode. Certificate verification is mandatory. |
| `RECOVERY_SMTP_SENDER` | `elettra@supsi.ch`; simulated From in Mailpit, authorized institutional sender when SMTP is available. |
| `RECOVERY_SMTP_USERNAME` and `RECOVERY_SMTP_PASSWORD` or `RECOVERY_SMTP_OAUTH_TOKEN` | Optional approved SMTP authentication; password and OAuth2 are mutually exclusive. Secrets are excluded from dumps/repr and consumed out of flat dotenv extras. |
| `PASSWORD_RECOVERY_WORKER_DATABASE_URL` | Explicit worker login with only `elettra_recovery_worker` rights. |
| `PASSWORD_RECOVERY_MAINTENANCE_DATABASE_URL` | Separate cleanup login with only `elettra_recovery_maintainer` rights. |

JWT/audit/encryption/binding keys must be separate. Generate keys with a secure
random generator and keep them in ignored `*.env` files or the environment's
secret store, never in committed YAML, command arguments, logs or screenshots.
Invalid explicit configuration does not silently fall back to another mode.
Mailpit/unencrypted remote SMTP is rejected outside local mode.

## Delivery, retries and cleanup

Run `python -m scripts.password_recovery_worker` as a separate service, or use
`--once` to process at most one job. Claims use `FOR UPDATE SKIP LOCKED`, a
persisted lease UUID and at most three attempts. The claim transaction commits
before preparation. User snapshots are selected read-only with the worker's
column grants; the worker does not acquire an account lock while holding a job
update lock. Conditional job updates, binding rechecks and the confirmation
transaction handle concurrent account changes. Retryable SQL failure rolls
back preparation; any already-prepared SMTP retry uses the persisted token.

The worker generates a reset token only while preparing an eligible request,
stores its digest/binding, and commits the encrypted prepared payload before
SMTP. It checks the bound user and captured lease again before sending. It does
not update account passwords or grant sessions. An informational completed-change
notification is still sent if another password change happens in the meantime;
it contains no reset token and is not a pending recovery authorization.

SMTP uses the standard Python client inside a private subprocess. Message and
authentication data travel on stdin, not the command line; provider diagnostics
are withheld. The parent kills and reaps the subprocess after the overall
15-second deadline, so a stalled network thread cannot continue past its lease.
TLS certificates are verified. Authentication/recipient failures stop a job;
transient failures retry after at least 30/120 seconds, using the same prepared
link, fixed expiry and Message-ID. SMTP acknowledgement loss can duplicate an
email but cannot authorize a second reset. Terminal payloads are erased.

The worker also expires jobs and finalizes an exhausted/crashed lease without
a fourth attempt. Cleanup previews by default:

```bash
python -m scripts.password_recovery_worker --cleanup
python -m scripts.password_recovery_worker --cleanup --apply --batch-size 100
```

Cleanup uses its dedicated login and removes only unusable recovery rows in
bounded batches. Run cleanup at least hourly, repeating bounded batches until empty. Bound each
run and alert if the remaining backlog would exceed the 24-hour cleanup ceiling.
No existing audit/business retention or user data is rewritten.

## Local email without an institutional account

`docker-compose.password-recovery.local.yml` is an optional overlay for a fully
configured local stack. It supplies Mailpit and a separate worker profile; it
does not activate recovery by default or grant service memberships. Mailpit has
no SMTP relay configuration, no SMTP host port, and its UI binds only to loopback
(default `http://localhost:18025`). Allowed hosts are explicit. The image is
pinned to the verified v1.34.0 manifest digest. No `elettra@supsi.ch` credentials
are needed; all recipient messages remain in the local mailbox.

Bring up the profile only after the compatible local SQL/grants, private keys
and service URLs are explicitly prepared. Do not run a second Compose project
against the existing application's volumes or change its database as a setup
shortcut. The final integration tests use a separately owned disposable stack.

The SMTP implementation follows the [Python 3.12 SMTP client contract](https://docs.python.org/3.12/library/smtplib.html).
Mailpit version information was checked against its [official releases](https://github.com/axllent/mailpit/releases/tag/v1.34.0).

## Operational diagnostics and audit

`python -m scripts.password_recovery_worker --status` uses only the explicit
maintenance DSN and reports aggregated counts by purpose/state and the oldest
pending age in seconds. It returns no recipient, user/job ID, token digest,
payload, key or SMTP credential. An old pending age, increasing failed jobs or
nonzero expired jobs requires operator investigation; SMTP acceptance alone
does not establish mailbox delivery. Poll this command using the deployment’s
existing monitoring; it is not a new unauthenticated HTTP status endpoint.

The supervisor sees sampled anonymous request/rejection signals and the
transactional `account.password_changed` event with `method=password_recovery`.
Only the successful account event names its owner. Public recovery session
revocations have an anonymous actor. Audit and delivery failures log stable
messages without provider details; the existing security-audit readiness signal
tracks audit failures. Rejection sampling failures never convert a rejection
into a success, and a committed request remains accepted if its sampled signal
cannot be recorded. Password changes, audit, revocations and completion enqueue
remain one atomic transaction.

The API requires the same environment mode for recovery and Turnstile; missing
or mismatched CAPTCHA configuration fails startup/readiness and public requests
closed. Workers do not need a CAPTCHA secret. The Compose worker disables the
backend image’s HTTP healthcheck because it has no HTTP listener; process restart
and aggregate queue diagnostics provide its operational signal.

OAuth2 accepts an externally managed bearer token. Token acquisition/refresh is
not an institutional identity integration in this feature: the deployment must
rotate/reload it through its existing secret process. IT’s final SMTP method
remains to be configured and verified when the authorized account is available.
