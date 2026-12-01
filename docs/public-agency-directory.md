# Public agency reads: backend step 1

The registration directory is deliberately public. Both read routes share a
bounded metadata rate budget, separate from login, registration/CAPTCHA,
password recovery, network preview and supervisor counters. No JWT, cookie or
user affiliation changes their output. Other agency details/writes retain their
existing authentication dependencies.

## New directory

`GET /api/v1/agency/agency-options` accepts no query parameters and returns:

```json
{"schema_version":1,"items":[{"id":"<UUID>","agency_name":"Agency name","gtfs_agency_id":"GTFS code"}]}
```

Only those three columns are selected. All current agencies are ordered by name
and UUID. The complete JSON is validated before caching for one hour per API
worker; cached requests do not query PostgreSQL. Concurrent misses share one
fill. Failed/cancelled/oversized fills are not cached; no partial directory is
returned. Success is `public, max-age=3600` by default, with no user-specific
variation. A restart clears the in-memory snapshot; otherwise it expires after
the configured interval.

## Existing public list

`GET /api/v1/agency/agencies/` keeps its JSON array and nine existing GTFS fields,
`skip`, `limit` (1–100), case-insensitive name/code search and existing wildcard
semantics. The ordering remains name then UUID. Parameterized SQL is retained.
Its per-page DB read now has a timeout and response/text bounds. Searches over
100 characters, NUL characters and offsets outside PostgreSQL's signed bigint
range are rejected. Extra legacy query parameters remain ignored for
compatibility. Responses use `no-store` so pages/searches cannot be mixed in a
shared cache. This legacy route shares the new directory's rate budget, so
alternating endpoints or changing query strings does not reset that budget.

## Resource bounds and proxy trust

Optional `public_agencies` YAML settings (existing configurations need no edits):

```yaml
public_agencies:
  requests_per_minute: 60
  max_client_keys: 4096
  trusted_proxies: []
  cache_seconds: 3600
  max_directory_rows: 5000
  max_response_bytes: 2097152
  read_timeout_seconds: 3
```

Limits apply per API process even when `ELETTRA_TESTING=1`. At the IP budget or
client-key capacity limit, the API returns `429`, a positive `Retry-After`, and
`Cache-Control: no-store`. Expired client keys are removed, and new keys cannot
evict live budgets. A rotating set of clients cannot grow process state without
bound. This is a per-process guard, not a distributed limiter.

By default all forwarding headers are ignored: even a private/loopback peer
cannot claim another IP. Add only the actual proxy IP or narrow proxy network
to `trusted_proxies`; `/0` and wildcard trust are rejected. Only `X-Real-IP`
from those peers is accepted, as one valid IPv4/IPv6 address. Align this with
Uvicorn's proxy trust and the reverse-proxy topology. The edge must overwrite
client-supplied forwarding headers, and clients must not bypass that edge to
reach an exposed backend. The legacy authentication and network-preview IP
helpers are unchanged in this step.

Reads have both an application deadline and transaction-local PostgreSQL
statement timeout. Directory size, serialized bytes and every selected text
field are bounded (4096 characters per field). If stored data exceeds a bound,
the API returns generic `503`, `Retry-After: 5`, and `no-store`, rather than
silently dropping rows or truncating values. No record is rewritten or deleted.
Database error details are never returned to the caller.

## Validation and remaining work

Run `bash scripts/test_supervision_schema.sh --public-agencies` for focused
policy/cache/HTTP and authorization regressions on an isolated tmpfs PostgreSQL
container. The guarded database is named `elettra_supervision_tests`; the
application database is never used. Tests exercise real 429s, spoofed headers,
bounded client state, concurrency, failures, deadlines, complete/minimal data,
legacy pagination/search/fields and unchanged authenticated routes.

Step 2 still adds a dedicated Nginx rate/cache policy for the new route and rate
protection for the legacy list, with coherent query validation before cache
lookup. Protecting only the new URL would leave the old public URL as a bypass.
Edge limits must use separate zones from authentication and network previews.
Steps 3–4 add the public frontend cache and integrate it into registration.
The supervisor endpoint remains separately protected and unchanged.

No database schema, grants, SQL migration or data migration is required. This
commit does not deploy/restart local, staging or production services and does
not change the frontend.
