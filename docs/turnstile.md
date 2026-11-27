# Turnstile authentication protection

Public registration now requires a token verified by the asynchronous Siteverify
client. Login requires a token after repeated incorrect credentials. The frontend
registration form obtains a token from the reusable widget. The login form
mounts that widget only when the backend requires verification.

An absent `turnstile` section still allows the rest of the application to start,
but registration returns HTTP 503. An explicitly configured section is validated
when settings load, before the application starts. `TurnstileVerifier(None)`
always refuses verification; missing configuration never opens registration or
a login that requires CAPTCHA. A clean login without a token does not contact
Cloudflare and can still succeed without Turnstile configuration.

For the Compose overlay, environment matrix, live local smoke test, and deployment
order, see [environment setup and integration checks](turnstile-rollout.md).

## Local development

Add this section to the ignored local configuration selected by
`ELETTRA_CONFIG_FILE`:

```yaml
turnstile:
  mode: local
  secret_key: "1x0000000000000000000000000000000AA"
  timeout_seconds: 5
```

This is an official, public Cloudflare test secret. The corresponding visible
frontend test sitekey is `1x00000000000000000000AA`. Neither consumes a widget in
the account. Local mode accepts only official test secrets and still performs a
real HTTPS request to Cloudflare; it is not an offline bypass.

The other official test secrets are supported for failure scenarios:

| Secret | Expected response |
| --- | --- |
| `1x0000000000000000000000000000000AA` | Accept a dummy token |
| `2x0000000000000000000000000000000AA` | Reject a dummy token |
| `3x0000000000000000000000000000000AA` | Report an expired/already used token |

Cloudflare's successful dummy response contains hostname `example.com` and no
action. Only explicit `local` mode accepts this contract, and only for the dummy
token `XXXX.DUMMY.TOKEN.XXXX`. Real hostname/action checks are not disabled by
`APP_DEBUG` or `ELETTRA_TESTING`.

## Real environments

Use `mode: staging` or `mode: production`, the matching real secret, and an
explicit list of allowed hostnames. Test secrets, empty credentials,
placeholders, and missing hostnames are rejected. Mode defaults to `production`
when omitted from a configured section, so an omitted mode cannot enable tests.

For staging the hostname is `isaac-elettra.dacd.supsi.ch`, without `http://`, port
`55558`, or a path. The backend matches exact normalized hostnames, including
rejecting unlisted subdomains, even if Cloudflare's widget configuration allows
them. It also requires the expected action, either `register` or `login`.

Cloudflare's dashboard widget mode **Managed** is separate from this
application's environment mode. One widget per real environment serves both
registration and login; their actions distinguish the requests. Official local
test keys do not require another dashboard widget. An always-pass test widget
may complete immediately: that checks integration, not real bot detection.

Exported environment variables override the selected YAML/JSON configuration:

| Variable | Setting |
| --- | --- |
| `TURNSTILE_MODE` | `local`, `staging`, or `production` |
| `TURNSTILE_SECRET_KEY` | Backend-only secret |
| `TURNSTILE_ALLOWED_HOSTNAMES` | Comma-separated hostnames |
| `TURNSTILE_TIMEOUT_SECONDS` | Total request deadline and HTTP phase timeout; default 5, maximum 30 seconds |

Empty/invalid overrides fail validation instead of falling back to file values.
Set variables in the process/container environment, or use the YAML section;
these overrides do not rely on loading shell variables from a dotenv file.
Never place real secrets in source control or frontend runtime configuration.

## Registration API

`POST /auth/register` requires the existing account fields plus `captcha_token`:

```json
{
  "company_id": "11111111-1111-4111-8111-111111111111",
  "email": "new@example.com",
  "full_name": "New user",
  "password": "Unique!Passw0rdXy",
  "captcha_token": "token-issued-by-the-widget"
}
```

Schema validation runs first, followed by rate limiting, CAPTCHA verification
with expected action `register`, the password-breach check, email lookup, hashing,
and account creation. The [shared request counters](auth-attempt-counters.md)
commit before verification, including when CAPTCHA fails. No password-breach
request or user-account query/write occurs when the CAPTCHA fails. The token is write-only and excluded from model dumps,
representation, persistence, and successful API responses.

A missing token or invalid field type returns the existing HTTP 422 validation
response. A rejected, empty, expired or already used token returns HTTP 403 with
structured `detail`, for example:

```json
{
  "detail": {
    "code": "captcha_invalid",
    "message": "Security verification is required. Please try again."
  }
}
```

Provider/configuration failures return HTTP 503 and code `captcha_unavailable`.
The existing generic duplicate-email error and default `analyst` role remain in
place after a successful verification. The authenticated admin user-creation
endpoint is outside public registration and does not require this token.

## Conditional login API

`POST /auth/login` retains `email` and `password`, and accepts an optional,
write-only `captcha_token`. After 3 incorrect credential checks in a rolling
600-second window for the normalized email, the next attempt requires a token
verified for action `login`. Changing IP address or email case does not reset
this state. Existing accounts and unknown emails follow the same logic.

Incorrect credentials return HTTP 401 with `WWW-Authenticate: Bearer` and:

```json
{
  "detail": {
    "code": "invalid_credentials",
    "message": "Incorrect email or password",
    "captcha_required": false
  }
}
```

The third failure still returns HTTP 401 with the same generic message, but
`code: "captcha_required"` and `captcha_required: true`. This tells the frontend
to mount the widget before the next attempt. Clients must inspect this structured
detail rather than expecting the former plain-string credential error.

Once required, a missing/empty token returns HTTP 403 and `captcha_required`
without checking the password, even if it is correct. Rejected or expired tokens
use the same 403 codes as registration; provider/configuration failures return
HTTP 503 and `captcha_unavailable`. These responses include
`captcha_required: true`. CAPTCHA failure does not add password failures or
clear them, but still consumes the separate request quota.

Any supplied token is verified, even below the failure threshold. A successful
CAPTCHA followed by an incorrect password returns HTTP 401 and leaves the gate
active; the next attempt needs a fresh token. Only successful credential
authentication clears failures. The JWT response is unchanged. Failure state is
committed before returning HTTP 401 or issuing a JWT, and successful login does
not reset request quotas. Expiry naturally removes the requirement.

The [shared counter settings](auth-attempt-counters.md) configure threshold and
retention. The failure row remains locked through verification, credential
lookup and outcome recording, so parallel attempts cannot bypass the threshold.
Credential lookup uses that same database connection. Storage/credential-query
deadlines and the provider's own timeout bound these phases independently;
cancellation rolls back and releases the lock. Database failures return generic
HTTP 503, without an in-memory fallback.

The frontend preserves the boolean hint and error code, displays the login
widget when required, and sends a fresh token on the next verified attempt. It
does not count failures itself or retry login automatically. Coordinate frontend,
backend, and migration 012 when preparing a deployment.

## Verification service

```python
from app.core.turnstile import TurnstileVerifier, TurnstileVerificationError

verifier = TurnstileVerifier(settings.turnstile)
await verifier.verify(token, action="register")
```

The verifier returns only on success. The registration route translates
`TurnstileVerificationError.code` into the application API response:

| Code | Meaning |
| --- | --- |
| `captcha_required` | No token was supplied |
| `captcha_invalid` | Invalid input, rejected token, hostname mismatch or action mismatch |
| `captcha_expired_or_duplicate` | Cloudflare reported `timeout-or-duplicate` |
| `captcha_unavailable` | Missing configuration, bad provider credentials, network failure, timeout or malformed response |

Only the fixed HTTPS Siteverify endpoint receives the secret and token, in a
POST body. Redirects are not followed. Neither provider payloads nor HTTP
exception messages are exposed by application errors. There are no automatic
retries, because redemption retries require explicit idempotency handling.
HTTP 400 JSON responses are interpreted as provider failures, including the
`missing-input-secret` response observed during the connectivity check.

Cloudflare enforces token expiration and redemption. Its replay detection is
eventually consistent, so this client alone does not guarantee atomic,
application-level one-time use for concurrent requests. The shared login lock
serializes attempts for one normalized email, but does not implement a global
token-replay registry across accounts or registration requests.

## Operational troubleshooting

| Symptom | Interpretation and next check |
| --- | --- |
| Widget passes, API returns 403 | Check fresh proof, the matching environment's sitekey/secret, exact allowed frontend hostname and expected action |
| API returns `captcha_unavailable` (503) | Check selected backend settings, credentials and outbound HTTPS from the actual API container |
| Generic authentication 503 | Check PostgreSQL availability, migration 012/readiness and counter-storage deadlines |
| HTTP 429 despite successful verification | Independent request quota is exhausted; honor `Retry-After` |
| Correct password rejected until verification | Expected once the email has reached the failure threshold |
| Ordinary login has no widget/provider request | Expected below the threshold; configuration is needed when a check is required |

No inbound Cloudflare connection to the private staging server is needed. The
user's browser loads the widget script and the backend posts to Siteverify over
outbound HTTPS. Test connectivity from the API container, not just the host.
An unauthenticated connectivity probe can return HTTP 400 with
`missing-input-secret`: that demonstrates connectivity, not successful token
verification. Python's `urllib` raises `HTTPError` on that response; inspect its
status/body instead of treating it as a network failure. See the
[environment guide](turnstile-rollout.md#connectivity-checks) for commands.

Never troubleshoot by publishing the secret or logging submitted tokens,
passwords or JWTs. A successful widget display alone does not verify the
server-side path, and test keys must not be used to assess production protection.

## Dedicated offline tests

Provider HTTP calls use `httpx.MockTransport`. The tests cover configuration and
environment overrides, staging/production boundaries, both actions, dummy
responses, invalid tokens, provider errors, malformed JSON, redirects, network
failures, total deadlines, cancellation, and secret redaction. Additional API
tests mount the real registration router on an isolated FastAPI app and use a
recording database fake to verify ordering and the absence of side effects.

These specific tests do not import the application entry point, connect to a database or
require the staging stack. From the backend repository, run:

```bash
ELETTRA_CONFIG_FILE=config/elettra-config.image.yaml PYTHONPATH=. \
  taskset --cpu-list 0-7 .venv/bin/python -m pytest --noconftest -q \
  tests/auth/test_turnstile.py tests/auth/test_registration_captcha.py \
  tests/auth/test_login_captcha.py \
  tests/test_runtime_secrets.py
```

The narrow `--noconftest` invocation avoids the integration suite's database
fixtures for these independent modules only. Do not use it to bypass the
staging safety checks when running full-application/database tests. Choose up to eight allowed
CPUs if the machine does not permit CPU IDs 0–7. The same tests are also collected
by the normal complete backend suite in its prepared test environment.

Existing API tests that register temporary users now send `CAPTCHA_TEST_TOKEN`
from `test_support.captcha`. The normal test suite installs an explicit FastAPI
dependency override that uses the real verifier with a simulated provider; it
does not bypass verification in application code. The mock accepts only the
official dummy token, so missing and invalid tokens remain rejected.

## Provider documentation

- [Server-side validation](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/)
- [Official test keys and dummy responses](https://developers.cloudflare.com/turnstile/troubleshooting/testing/)
