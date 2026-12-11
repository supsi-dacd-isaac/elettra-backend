# Email verification mail service (step 3)

The [verification contract](email-verification-contract.md) and
[schema 018](email-verification-storage.md) now have typed opt-in settings,
authenticated encrypted envelopes, four-language text/HTML messages and a
separate delivery/maintenance command. This step does not wire registration,
confirmation, invitations or profile changes to the new queue. The current
registration endpoint and frontend are unchanged; do not deploy the partial
feature or migrate the running application's database yet.

The [step 4 workspace contract](personal-workspaces-contract.md) now defines one
account with several private company workspaces and the revised 20-step plan.
This page describes the unchanged step 3 implementation; step 13 will adapt
its agency/credential bindings and invitation authority. Workspace selection
must not mutate credentials or invalidate verification/recovery links.

## Configuration and private values

Use an `email_verification` YAML section or the variables below. The flag
defaults to false, independently of password recovery. Existing installations
need no new secrets while disabled. Enabling these settings configures the mail
service; target registration activation is step 14 and remaining account flows
are step 15 in the revised plan.

| Variable | Meaning |
| --- | --- |
| `EMAIL_VERIFICATION_ENABLED` | Explicit mail-service opt-in; default false. |
| `EMAIL_VERIFICATION_MODE` | `local`, `staging` or `production`. |
| `EMAIL_VERIFICATION_PUBLIC_BASE_URL` | Fixed frontend URL ending `/elettra/`; HTTP loopback allowed locally, HTTPS required otherwise. No query, fragment or embedded credentials. |
| `EMAIL_VERIFICATION_ENCRYPTION_KEYS` | Secret JSON map of version identifiers to base64-encoded 32-byte random AES keys. |
| `EMAIL_VERIFICATION_BINDING_KEYS` | Independent versioned 32-byte random HMAC keys, with the same encoding. |
| `EMAIL_VERIFICATION_ACTIVE_ENCRYPTION_KEY` / `EMAIL_VERIFICATION_ACTIVE_BINDING_KEY` | Existing key versions used for new envelopes/bindings. |
| `VERIFICATION_MAIL_TRANSPORT` | `mailpit` locally, `smtp` in staging/production. |
| `VERIFICATION_SMTP_HOST`, `VERIFICATION_SMTP_PORT`, `VERIFICATION_SMTP_TLS` | Non-relaying local Mailpit with `none`; approved remote SMTP with certificate-verified `starttls` or `implicit`. |
| `VERIFICATION_SMTP_SENDER` | Uses the existing authorized sender policy shared with password recovery. |
| `VERIFICATION_SMTP_USERNAME` and `VERIFICATION_SMTP_PASSWORD` or `VERIFICATION_SMTP_OAUTH_TOKEN` | Optional approved SMTP authentication. Password and OAuth2 are mutually exclusive. |
| `EMAIL_VERIFICATION_WORKER_DATABASE_URL` | Explicit restricted login belonging to `elettra_verification_worker`. |
| `EMAIL_VERIFICATION_MAINTENANCE_DATABASE_URL` | Separate restricted login belonging to `elettra_verification_maintainer`. |

Keyrings, SMTP authentication secrets and service DSNs are excluded from settings dumps and
repr and consumed out of flat dotenv extras. Configuration errors hide input
values. Store private values in ignored files or the environment's secret store,
never in committed configuration, command arguments, logs or screenshots.
Verification keys must be distinct from each other, JWT/audit secrets and any
configured password-recovery keys. Sharing the SMTP transport does not share
proofs or cryptographic keys. Workers need no Turnstile secret.

The sender policy already contains the institutional address in the earlier
recovery implementation. This step adds no institutional credentials and does
not resolve the separate decision about publishing that existing address in Git
history. Real institutional SMTP still needs operator configuration and a later
delivery check.

Local mode accepts only loopback frontend URLs and credential-free Mailpit on
an allowed local service/loopback host. Remote modes require HTTPS and verified
SMTP TLS even when staging itself is reachable only inside the institutional
network. The current HTTP staging URL therefore needs an HTTPS arrangement
before enabling this feature there. SMTP OAuth2 uses an externally managed
token; acquisition and renewal belong to the deployment's secret process.

## Payload and message boundaries

Request and job payloads use fixed-size AES-GCM envelopes with separate
`elettra-email-request-v1` and `elettra-email-job-v1` authenticated namespaces.
Context includes the immutable row UUID and purpose; job context also includes
the delivery kind. Only allowlisted email/language/name or delivery fields are
accepted. Pending registration never stores a password. Email identity HMACs
retain the existing strip/casefold convention without collapsing aliases.

Verification proofs have 256 random bits and a purpose-separated digest that
cannot be used as a password-reset digest. Their HMAC binds request identity,
email, purpose, target/inviter/agency, role, credential generation, key version
and original timestamps. Changes to the bound account or inviter authority are
checked during preparation and again immediately before SMTP. Confirmation
must independently recheck all authority in its transaction in later steps.

Messages support English, Italian, French and German with plain text and HTML:

| Purpose | Fragment route | Message |
| --- | --- | --- |
| `registration` | `#verify-email?token=…` | Review name/agency and choose a password; opening alone creates no account. |
| `email_change` | `#confirm-email-change?token=…` | Explicitly confirm the replacement address. |
| `invitation` | `#accept-invitation?token=…` | Review the invitation and choose a password. |
| `email_changed_notice` delivery kind | No link | Notify the previous mailbox of a completed address change, without a token or replacement address. |

All links expire at the request's original acceptance plus 24 hours. Retries
and later jobs attached to that request inherit the same expiry. The three
frontend routes and corresponding API flows are contracts for later steps;
templates do not make those routes operational yet.

## Worker and maintenance

After a compatible deployment is explicitly prepared, use the same backend
image with a separate command:

```bash
python -m scripts.email_verification_worker
python -m scripts.email_verification_worker --once
python -m scripts.email_verification_worker --status
python -m scripts.email_verification_worker --cleanup
python -m scripts.email_verification_worker --cleanup --apply --batch-size 100
```

Every mode requires an explicit `ELETTRA_CONFIG_FILE` and the appropriate
service DSN **in the environment**. There is no fallback to API credentials.
Delivery requires enabled settings; status/cleanup can operate while delivery
is disabled. Startup validates schema 018 and the exact effective service
privileges. Delivery and maintenance use separate identities and never acquire
recovery-group membership. No service, schedule or Compose profile is installed
or started by this change. A deployed worker has no HTTP listener; disable the
API image's HTTP healthcheck when defining that separate service.

Claims use `FOR UPDATE SKIP LOCKED`, a persisted 30-second lease and at most
three attempts. Preparation commits the proof digest and encrypted token before
SMTP. Retries reuse that token, original expiry, Date and Message-ID. Transient
failures wait at least 30/120 seconds; permanent failures stop. A stale worker
cannot finish another lease or invalidate its proof. Expired jobs and exhausted
crashed leases are redacted without a fourth send attempt.

The shared private SMTP subprocess receives message/authentication data on
stdin, enforces the overall 15-second send deadline and is killed/reaped on
timeout or cancellation. Provider details are withheld from logs. SMTP delivery
is at least once: acknowledgement loss can produce duplicate messages. The
worker never creates users, consumes proofs, changes passwords or grants access.
An email becoming stale after the last pre-send check remains subject to the
later confirmation transaction's binding checks.

Cleanup previews by default, then applies bounded batches of 1–500 rows per
phase in separate transactions. Preview counts are advisory: cascades and
concurrent processing can reduce later applied counts. Apply rechecks eligibility
and respects the SQL guards with the existing DELETE-only job/proof grants.
It removes only unusable verification requests/jobs/proofs, preserves live
proofs and unexpired queued address-change notices, and never alters account
evidence, actual users, saved work or supervision history. In deployment, run
bounded cleanup at least hourly and alert on a backlog approaching the contract's
24-hour retention ceiling. Scheduling remains a deployment task.

Status reports counts by delivery-kind/state, oldest pending age and
expired pending request count. It exposes no email, identifier, digest, payload
or secret. Retain old encryption and binding key versions until outstanding
24-hour requests/jobs are unusable and their cleanup completes; removing a
required version fails closed. Do not substitute recovery keys during rotation.

## Local verification

```bash
bash scripts/test_supervision_schema.sh --email-verification-mail
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --email-verification-mail
```

The runner uses an owned disposable PostgreSQL database, bounded tmpfs and at
most eight logical CPUs. Tests exercise actual SQL, crypto and restricted login
grants with a recording SMTP boundary. Shared transport tests stub the SMTP
client and exercise TLS, private stdin, provider errors and subprocess timeout.
They do not send institutional mail or change the live application's database.
Full API/frontend/Mailpit integration belongs to the later implementation gates.

### Recorded local verification, 2026-12-10

| Check | Result |
| --- | --- |
| Expanded mail/storage/privilege/SMTP/container-context gate on PostgreSQL 18 | 244 passed |
| Same gate on PostgreSQL 16 | 244 passed |
| Python syntax, shell syntax, workflow YAML and relative documentation links | Passed |
| Local worker CLI `--help` smoke | Passed |

These gates include the dedicated verification mail cases and existing recovery
regressions; counts overlap. The pre-existing passlib `crypt` deprecation warning
is unchanged. No complete scientific-backend or frontend suite was rerun for
this backend mail step. The live application's schema, service lifecycle and
mail configuration were left unchanged. No real email was sent, image built,
release created or branch pushed. Disposable test containers were removed.
