# Shared authentication attempt counters

Public login, registration, and email-availability probes use PostgreSQL sliding
windows shared across workers and backend restarts. Each endpoint has independent
budgets for IP address, normalized email address, and the IP/email pair. There is
no in-memory fallback or application flag that disables enforcement.

## Default budgets

| Endpoint | Window | Per IP | Per email | Per IP/email pair |
| --- | --- | --- | --- | --- |
| Login | 60 seconds | 60 | 20 | 10 |
| Registration | 3600 seconds | 30 | 5 | 5 |
| Email availability | 60 seconds | 60 | 20 | 20 |

These are request budgets, including successful requests and failed CAPTCHA or
authentication attempts. Schema validation happens first; malformed requests
rejected by FastAPI do not reach the counters. All three budgets must admit a
request. A rejected request receives HTTP 429 and a `Retry-After` header in
seconds. Database failures and storage timeouts return a generic HTTP 503.

The counter transaction commits before CAPTCHA verification, password-breach
checks, password authentication, or account creation. Rolling back account
creation cannot erase the consumed request budget. Registration remains
protected by the [Turnstile verifier](turnstile.md).

## Storage and concurrency

`public.auth_attempt_counters` stores an HMAC key, a bounded array of event
timestamps, and an expiration timestamp. It stores no plaintext IP addresses,
emails, passwords, CAPTCHA tokens, or provider secrets. Identity normalization
uses stripped, case-folded email addresses and the existing trusted-proxy
boundary from `app/core/rate_limit.py`.

HMAC-SHA256 uses the backend JWT signing secret (`APP_SECRET_KEY` or the selected
configuration's `auth.secret_key`). All replicas must share that secret. Rotating
it resets active counter identities; the old rows expire naturally. Endpoint,
dimension, and window length are included in the hash. Changing a window length
also starts a new budget; changing only its maximum preserves existing events.

An atomic PostgreSQL upsert acquires row locks in IP, email, then pair order. The
database clock is sampled after acquiring each lock. Concurrent workers cannot
admit more requests than a bucket's quota. Each sliding window considers only
events newer than `now - window_seconds`. Rejection adds no event to the full
bucket and does not extend its expiration. Earlier dimensions that admitted the
request still count it; processing stops at the first exhausted dimension.
Checking IP first also prevents a blocked IP from creating unlimited rows by
rotating email addresses.

Expired rows are ignored for admission and removed opportunistically in bounded
batches (64 by default), using `FOR UPDATE SKIP LOCKED`. No background worker is
required. On an idle installation expired rows can remain physically present
until later traffic or an explicit `cleanup_expired()` call. Arrays hold at most
1000 timestamps; limits and windows are validated before startup. The storage
deadline defaults to 5 seconds and includes lock contention.

The same store provides `record_login_failure`, `count_login_failures`, and
`clear_login_failures`, with a separate namespace and a default 600-second
window. Login now uses `login_failure_window` to hold the failure-row lock across
the check, optional CAPTCHA, credential lookup, and outcome. By default the next
attempt after three incorrect credentials requires CAPTCHA. Parallel attempts
serialize per normalized email, across IPs and workers. Credential lookup uses
the locked session's connection, avoiding pool starvation from taking a second
connection while holding a counter lock. Incorrect credentials are committed
before returning HTTP 401; a successful login clears failures before issuing a
JWT. Clearing failures leaves request budgets intact. Provider errors and
cancellation roll back without recording a password attempt. See the
[login response contract](turnstile.md#conditional-login-api).

## Configuration

Defaults apply when `auth_counters` is absent. Override individual values in the
selected YAML/JSON file, for example:

```yaml
auth_counters:
  login:
    window_seconds: 60
    ip_limit: 60
    account_limit: 20
    pair_limit: 10
  registration:
    window_seconds: 3600
    ip_limit: 30
    account_limit: 5
    pair_limit: 5
  email_check:
    window_seconds: 60
    ip_limit: 60
    account_limit: 20
    pair_limit: 20
  failure_window_seconds: 600
  login_failure_threshold: 3
  cleanup_batch_size: 64
  storage_timeout_seconds: 5
```

Exported environment variables override the file:

| Prefix or variable | Fields |
| --- | --- |
| `AUTH_LOGIN_` | `WINDOW_SECONDS`, `IP_LIMIT`, `ACCOUNT_LIMIT`, `PAIR_LIMIT` |
| `AUTH_REGISTER_` | Same fields; maps to YAML `registration` |
| `AUTH_EMAIL_CHECK_` | Same fields |
| `AUTH_COUNTER_FAILURE_WINDOW_SECONDS` | Login failure retention |
| `AUTH_COUNTER_LOGIN_FAILURE_THRESHOLD` | Credential failures before the next attempt requires CAPTCHA |
| `AUTH_COUNTER_CLEANUP_BATCH_SIZE` | Maximum expired rows deleted per request |
| `AUTH_COUNTER_STORAGE_TIMEOUT_SECONDS` | Total storage deadline |

Limits, the failure threshold, and cleanup batches must be 1–1000; windows 1–86400 seconds; the storage
deadline must be positive and at most 30 seconds. Empty or invalid overrides fail
validation rather than reverting to defaults.

## Database migration

Existing databases require `db/migrations/012_auth_attempt_counters.sql` before
running this backend version. New databases initialized from
`db/elettra_schema_init.sql` already include the same table and index. The
migration is idempotent and does not rewrite account data. The runtime database
role needs `SELECT`, `INSERT`, `UPDATE`, and `DELETE` on this table.

Startup and authenticated `/api/v1/readiness` check that the table is readable.
A missing table prevents startup and produces unhealthy readiness, identifying
migration 012. Application startup never creates or migrates the table itself.

Automated SQL tests use disposable local databases. Migration 012 has also been
applied to the combined local workspace database for the live integration check.
No remote staging or production migration has been performed. Applying it to
those databases remains a separate deployment operation.

## Dedicated local tests

With the backend `.venv` installed, Docker available, and `postgres:18-alpine`
already cached, run from this repository:

```bash
scripts/test_auth_counters.sh
```

The script creates a temporary PostgreSQL container on a random loopback port,
uses only the disposable `elettra_auth_tests` database, limits itself and the
database to at most eight allowed CPUs, and removes its container on exit.
It does not read a deployment database URL, migrate the application database,
or restart application containers. The image is not pulled automatically.

The suite covers real SQL migration/idempotency, shared budgets, concurrent
admission, IP/email rotation, sliding expiry, quota reduction, bounded cleanup,
lock contention and cancellation, failure-state isolation, and route ordering
when CAPTCHA or authentication fails. It covers the third-error login hint,
conditional verification, account normalization, failure expiry/reset, and
parallel login attempts against independent guard/store instances. It also runs
the dedicated offline Turnstile, registration, and login API regression tests.

PostgreSQL tests can be run separately with `AUTH_COUNTER_TEST_DATABASE_URL`;
the fixture accepts only loopback and the exact database name
`elettra_auth_tests`. It truncates that database's counter table between tests.
Without the variable these SQL tests skip locally and fail in GitHub Actions.
The release workflow prepares a separate disposable database so SQL tests are
mandatory in CI.

The general API suite explicitly overrides the rate-limit dependency and supplies
fresh failure windows to isolate unrelated tests; it retains the real login
guard and verifier. Dedicated route tests use the real limiter and SQL store; no
`ELETTRA_TESTING` bypass exists in production counter code.
