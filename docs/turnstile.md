# Turnstile registration protection

Public registration now requires a token verified by the asynchronous Siteverify
client. Login does not require CAPTCHA yet; conditional login protection is a
later step. The frontend registration form obtains a token from the reusable
widget and sends it to this endpoint.

An absent `turnstile` section still allows the rest of the application to start,
but registration returns HTTP 503. An explicitly configured section is validated
when settings load, before the application starts. `TurnstileVerifier(None)`
always refuses verification; missing configuration never opens registration.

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
application-level one-time use for concurrent requests. Strict replay protection
can be added when routes and shared authentication state are integrated.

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
