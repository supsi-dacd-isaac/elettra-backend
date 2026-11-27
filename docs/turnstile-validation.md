# Final local Turnstile validation

Date: 2026-11-27. Reviewed backend revision `bf99ba6` and frontend revision
`2611184`, on the local `feat/turnstile-auth` branches. Both branches include
their fetched `origin/main` base. No merge, push, tag, staging deployment or
production deployment was performed.

## Results

| Check | Result |
| --- | --- |
| Backend authentication/provider/counter suite | 239 passed, including 27 tests on disposable PostgreSQL |
| Additional backend readiness and auth-hardening checks | 22 passed; 4 existing database-dependent cases were deselected |
| Complete frontend unit suite | 1043 passed |
| Complete source-browser collection, desktop and mobile | 1220 passed, 72 existing conditional skips; all 1292 cases accounted for |
| Complete optimized-bundle browser suite | 103 passed against Docker/nginx on local port 55558 |
| Optimized same-origin build (`npm run build:local`) | Passed; deployed HTML matches the final build |
| Live local registration/login/provider smoke | Passed with official Cloudflare test keys; temporary account removed |

The backend results cover authentication and readiness, not the complete fleet,
simulation and model backend suites. The live smoke exercises actual nginx,
FastAPI, password hashing, JWTs, PostgreSQL and Cloudflare test responses; the
frontend browser suites use deterministic API/provider mocks.

All test processes and their browser/server children were restricted to CPUs
0–7. The Docker frontend was restricted to the same CPUs during bundle checks.
An eight-worker source run produced six 30-second timeouts. All six passed on
unchanged code with the repository's standard four workers. Completed cases
were preserved in a manifest; the remaining 861 cases, including failures and
interrupted cases, completed with four workers (809 passed, 52 skipped). Together
with the preserved 411 passes and 20 skips this covers the full collection with
no missing or overlapping cases. No test was newly disabled to obtain a pass.
The CI configuration remains at four workers and 16 browser shards.

No proxy connection failures or missing test API mocks were found. The source
test server's global `/api/v1/version` response was checked as deterministic.
Concurrent real application traffic on port 55558 was distinguished from test
traffic by the browser user agent when inspecting nginx logs.

## Review and runtime

The review covered server verification deadlines and errors, real-mode hostname
and action checks, test-key boundaries, shared request quotas, serialized login
failure handling, migration/startup behavior, frontend token reset and cleanup,
language changes, and separation of public sitekeys from backend secrets. No
blocking issue or further application-code change was required.

The local frontend, API and OSRM are running. The normal Vite preview on port
9010 was restored after testing; port 55558 serves the verified Docker bundle.
Migration 012 is applied to the local database. The local environment continues
to use explicit `local` mode and official test credentials.

## Remaining environment work

Local implementation is complete. Before a later remote rollout, prepare the
compatible frontend/backend releases, configure real environment keys and exact
allowed hostnames, apply migration 012 there, and run the published CI and the
real-host smoke checks described in [the rollout guide](turnstile-rollout.md).
`TURNSTILE_MODE` selects the application environment (`local`, `staging`,
`production`); Cloudflare's dashboard widget mode `Managed` is a separate setting.

Real staging/production keys and real bot detection have not been exercised by
these local test-key checks. Cloudflare token-reuse detection and its network
convergence limitation remain documented in [the verification contract](turnstile.md).
