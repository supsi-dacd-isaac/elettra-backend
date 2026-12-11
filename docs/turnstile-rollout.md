# Turnstile environment setup and local integration checks

Frontend and backend changes are implemented on the dedicated local branches.
The full local flow has been verified with Cloudflare's official test keys.
This document prepares configuration and deployment steps; no staging or
production deployment has been performed.

## Environment values

| Environment | Frontend mode/sitekey | Backend mode/secret | Backend allowed hostnames |
| --- | --- | --- | --- |
| Local | `local`, official test sitekey | `local`, matching official test secret | May be empty; the dummy response uses `example.com` |
| SUPSI staging | `staging`, staging widget sitekey | `staging`, staging widget secret | `isaac-elettra.dacd.supsi.ch` |
| Production | `production`, production widget sitekey | `production`, production widget secret | Exact production frontend hostname(s) |

Use the same environment's widget for registration (`action: register`) and
conditional login (`action: login`). Development test keys do not require an
account widget. Enter hostnames without scheme, port, or path: staging's port
55558 is not part of `TURNSTILE_ALLOWED_HOSTNAMES`. Staging can remain private;
the browser and backend need outbound HTTPS access to
`challenges.cloudflare.com`.

The Docker frontend needs only `TURNSTILE_MODE` and `TURNSTILE_SITE_KEY`.
The backend needs `TURNSTILE_MODE`, `TURNSTILE_SECRET_KEY`, and (in real modes)
`TURNSTILE_ALLOWED_HOSTNAMES`. Never put the backend secret in frontend build
arguments, runtime JSON, or source control. Both real modes reject official test
keys; a local test environment accepts only official test keys.

Keep Cloudflare's dashboard widget mode **Managed**. This controls the visitor
challenge and is independent of `TURNSTILE_MODE`, which selects the application's
environment and permitted credential type.

## Connectivity checks

From the browser that will access the frontend, open
[the Turnstile script](https://challenges.cloudflare.com/turnstile/v0/api.js).
JavaScript source instead of a network/blocking error confirms that script can
be downloaded; a complete widget/registration check is still required later.

From the actual API container, run this probe without a secret. Replace the
container name with the service identified through Docker/Compose labels:

```bash
docker exec -i elettra-user-staging-api python - <<'PY'
import urllib.request
from urllib.error import HTTPError

request = urllib.request.Request(
    "https://challenges.cloudflare.com/turnstile/v0/siteverify",
    data=b"response=connectivity-test",
)
try:
    response = urllib.request.urlopen(request, timeout=10)
except HTTPError as error:
    response = error
print("HTTP:", response.code)
print(response.read().decode())
PY
```

Expected: HTTP 400 with `success: false` and `missing-input-secret`. This is a
successful connectivity check, not a successful CAPTCHA. DNS, TLS or timeout
errors need investigation from that container. The real widget and a complete
frontend/backend attempt verify the remaining environment and token checks.

## Optional backend Compose overlay

This repository's `app` service can receive runtime values via
`docker-compose.turnstile.yml`, alongside either backend Compose file. This
avoids editing the selected YAML settings file. For local development:

Keep the base Compose file's normal database, storage and other required
environment variables configured as usual; the following adds only Turnstile:

```bash
export TURNSTILE_MODE=local
export TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA
export TURNSTILE_ALLOWED_HOSTNAMES=
docker compose -f docker-compose.yml -f docker-compose.turnstile.yml config --quiet
```

These are public test credentials. Supply real credentials through the server's
secret/environment management. The overlay requires an explicit mode and secret;
staging/production also require hostnames at application validation time.
`TURNSTILE_TIMEOUT_SECONDS` defaults to 5 and can be overridden. Omitting the
overlay leaves file-based configuration available.

For an externally managed deployment, use the same overlay with
`docker-compose.external.yml`. First inspect the actual service's Compose labels:
the host may use a different service name, such as `api` or `backend`. The
overlay's `app` name must match the owning project before it is used there.
Rendering Compose only validates the configuration; it does not deploy it.

The combined local workspace uses a separate parent Compose project named
`elettra-local` (`backend`, `frontend`, `db`, `minio`, optional `osrm`). Its
untracked `compose.captcha.local` override supplies local keys and the local
frontend build. Do not apply the repository's `app` overlay to that project.

## Repeatable live check on the local workspace

With the combined local stack running, from the backend directory:

```bash
taskset --cpu-list 0-7 .venv/bin/python scripts/test_turnstile_local_stack.py
```

Choose at most eight allowed CPUs if IDs 0–7 are unavailable. This check requires
Docker access and real outbound HTTPS to Cloudflare; it is separate from the
deterministic automated suites.

Before any account writes it verifies named local Compose services, loopback
ports 55558/9005/9004, the backend/database network and credentials, the frontend
proxy target, and explicit always-pass test keys on both sides. It refuses real
environment modes, a remote database/upstream, leaked frontend secrets, or an
`ELETTRA_TESTING` runtime. It does not load operator login credentials.

The check:

1. Verifies the frontend runtime config and backend schema through nginx.
2. Rejects registration with missing/invalid tokens, then requests a link for a unique
   temporary address. With the local verification worker and Mailpit running,
   it reads the proof from the inbox, confirms an analyst account and verifies
   its first login. The default inbox port is 18025. Override it with
   `VERIFICATION_TEST_INBOX_PORT` when the local binding differs.
3. Verifies a real password login, JWT-backed `/auth/me`, three incorrect
   passwords, mandatory CAPTCHA even with the correct password, invalid CAPTCHA,
   verified success, and subsequent login without CAPTCHA after the reset.
4. Deletes the temporary account in `finally`, with an exact ID/email database
   cleanup fallback if login or API cleanup fails. It creates no agency, fleet,
   trip or simulation data. Request counters expire normally rather than being
   reset by the test.
5. Runs the actual verifier inside the backend container against Cloudflare's
   official always-fail and expired-token test secrets, without changing the
   running application's credentials.

It prints only outcomes, not passwords, JWTs, provider credentials or user data.
This proves integration and error handling with deterministic provider outcomes;
test keys do not measure real bot detection. Do not repeatedly run it as a load
test: live attempts intentionally consume the same local quotas as ordinary use.

The browser scenarios for both authentication forms are permanent frontend
tests, shared by source and compiled-bundle suites, with mocked providers for
determinism. A visible live widget has also been checked on both local URLs:
Vite at `http://127.0.0.1:9010/elettra/` and Docker/nginx at
`http://localhost:55558/elettra/`.

## Later deployment sequence

1. Prepare the real environment's frontend sitekey, backend secret, mode, exact
   allowed hostname, and compatible frontend/backend images.
2. Apply `db/migrations/012_auth_attempt_counters.sql` to that environment before
   starting the updated backend. Existing account data is not rewritten. Startup
   refuses a missing table; the authenticated readiness check includes it.
3. Deploy the compatible frontend/backend pair through their owning Compose
   projects. An old frontend cannot register against the new required-token API.
4. Confirm runtime JSON has only public values, health/readiness are successful,
   registration works, a clean login does not require CAPTCHA, and the next
   attempt after three incorrect passwords does. A live real-mode browser token
   must match its hostname and action; dummy tokens are refused.
5. If needed, roll back the compatible application pair and runtime settings.
   Leave migration 012 in place; rollback does not require dropping its table or
   removing user accounts.

See [API/configuration details](turnstile.md) and
[shared counter behavior and quotas](auth-attempt-counters.md).
