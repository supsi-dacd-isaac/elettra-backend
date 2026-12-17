# Global supervision API (step 6)

The [agency-independent monitoring follow-up](global-supervisor-monitoring.md)
now includes global users/sessions, separate global-versus-unknown counts and
preserved legacy work attribution. The new nullable fields and source are
additive v1 response changes. Frontend presentation and local cutover remain
follow-up steps 6 and 8; no deployed database is changed by this commit.

The thirteen `GET /api/v1/supervision/...` routes in the
[v1 contract](supervision-contract.md#6-supervision-api-v1) are implemented.
They require the current `supervisor` role and a valid bound session. Agency
administrators do not inherit this permission. Ordinary routers and ownership
helpers retain their scope; supervision never impersonates another user.

## Query and response contract

`GET /api/v1/supervision/agency-options` is the lightweight agency-filter
directory. It requires the same current supervisor role and valid session, but
returns only `{schema_version: 1, items: [{id, name}]}` for all current agencies,
ordered by name and ID. It accepts no filters and does not initialize the
historical reader or calculate users, saved-work counts or coverage. The
paginated `/agencies` endpoint returns agency identity, timezone and current user count.
Its optional `user_id` filter selects agencies where that user owns a personal workspace.
It can be combined with the agency name search and pagination.
`GET /overview?agency_id=…` returns `current_work_counts` for that agency across all saved records.
These inventory totals are independent of the selected activity period. The global overview returns null for this field.
Responses retain `private, no-store`; the frontend may keep this static
directory in memory for the current session. No SQL migration, data rewrite,
new grants or database cache table is required.

The typed OpenAPI schemas are in `app/schemas/supervision.py`. Lists retain the
existing pagination envelope and 20/50/100 page sizes, adding `meta`. Details
include `schema_version: 1`, `read_only: true` and typed references with
`available` and an internal detail URL when the target exists. Missing details
return 404. Unknown/repeated/inapplicable filters, invalid UUIDs, unsupported
kinds/statuses/actions and detail-context switches return 422. Name searches
are literal and case-insensitive, with SQL wildcard escaping. Ordering uses
descending timestamps/UUIDs and kind as the final run-union tie breaker.

Dates require a timezone and use `[from, to)`, increasing and at most 366 days.
Overview/events default to the last 30 days; other dated lists default to all
current saved records. A supplied start defaults the end to server now; a
supplied end defaults the start to 30 days earlier. Users filter creation time,
sessions login time, work saved creation time and events occurrence time.
Agencies have no persisted creation timestamp and reject date filters, as do
untimed supporting resources. No GTFS date, UUID order or user creation date is
substituted for agency creation time.

Overview separates current distinct active accounts (a valid session seen in
the last 15 minutes), retained successful logins, logical submissions and
physical prediction/optimization rows. Multiple sessions do not multiply active
users. Historical selections do not redefine current presence. Status counts
describe selected current physical records; `other` preserves unknown legacy
statuses. Deleted work contributes to retained events, not saved-record totals.
Agency distribution includes explicit agency/global/unknown scope buckets,
including historical agencies.

## Saved attribution and results

Recorded agency snapshots take precedence and are never rewritten. Operator
provenance follows with the explicit `preserved_before_global_scope` source and
its captured metadata. It survives affiliation and agency changes. When personal
workspaces are enabled, a saved or migrated workspace assignment supplies the
agency next and is labelled `workspace`. The run list and overview use this
same order. For remaining records, legacy attribution uses current owners, private parents, GTFS links and saved run
references. Consistent evidence is labelled `derived_current`; missing or
conflicting evidence yields `unknown` and integrity warnings. Invalid UUID
markers and malformed reference JSON stay inspectable without repair or unsafe
casts. Optimization reference arrays/maps expand to UUID relations for indexed
joins, avoiding all-runs-by-all-predictions JSON containment scans.

Details return explicit saved inputs and sanitized available results, with
`availability` of `available`, `not_computed`, `unavailable` or `not_applicable`.
No inference, optimization, routing, elevation, weather, summary rebuilding,
cache population or object-store download runs. Missing results stay missing.
Durations require recorded start/end timestamps. Saved block programmes and
annual energy snapshots retain unavailable references even after relational
children disappear. Required GTFS trip/stop data is read from local tables.

## Isolation, audit and privacy

Authentication/presence releases its transaction before a dedicated `REPEATABLE
READ, READ ONLY` transaction starts. Counts and items share a snapshot; later
pages are live views. PostgreSQL rejects accidental business writes. Each read
statement has a five-second timeout; SQL or typed-output failures return a redacted 503.

Details are materialized before releasing the snapshot connection. A separate
writer then commits one `supervision.detail_viewed` event with verified actor,
session, target, owner/agency context and a fixed section. The existing audit
deadline applies; failure/timeout withholds private data with 503 and degrades
audit health. Releasing the reader first supports a one-connection pool. Lists
and overview do not create recursive read events. Only presence and detail
history are intentional writes; inspected business records are not changed.

Every response on this path, including errors, uses `Cache-Control: private,
no-store` and varies by authorization. User projections never select password
hashes. Events exclude pseudonyms, key versions and deduplication keys; metadata
is revalidated per action, including historical/operator rows. Security metadata
returns only registered endpoint templates. Saved JSON removes credentials,
internal markers, raw diagnostic errors, process details, network identity and
private URLs/object names. Related URLs use fixed internal routes and UUIDs.

## Retention and coverage

`meta` reports server time, activation, guaranteed retained intervals, sampling
and completeness per applicable source. Shared deployment settings are:

```yaml
supervision:
  activity_retention_days: 180
  security_retention_days: 30
  ended_session_retention_days: 30
```

Values are validated as positive and at most 3650 days. Queries enforce cutoffs
even before physical cleanup exists. Old valid sessions remain visible; ended
sessions age from the earlier of revocation and expiry. Login/presence summaries
use retained observations and do not reconstruct missing history. Coverage is
conservative before activation, beyond retention or into the future. Security
counts are sampled observations. Saved-work coverage describes current records,
independent of retained audit history.

Migration 015 adds monotonic history floors used by coverage metadata after
physical cleanup, longer retention or restore. It leaves installation/activation
unchanged; surviving older rows remain visible as partial history. Physical
cleanup is implemented by the separate
[maintenance command](supervision-maintenance.md); the frontend inspection flow
is implemented. Release selection, staging and production remain separate later
operations; no real supervisor is provisioned by repository checks.

## Verification

`bash scripts/test_supervision_schema.sh --api` uses an explicitly disposable
PostgreSQL database. It covers every surface, authorization/sessions, filtered
counts/pagination, read-only snapshots, concurrent inserts, retention/coverage,
legacy attribution, unavailable/deleted sources, privacy canaries and mandatory
detail auditing. The complete backend suite includes these regressions when
its isolated database variables are configured.

Validated on 2026-11-27: 252 targeted tests passed on disposable PostgreSQL 18.
The complete backend suite passed on isolated PostgreSQL 16 with 1865 passed,
79 skipped and five warnings. Skips require datasets/configuration absent from
the isolated environment. No deployment database or external provider was used;
no release, push, migration or deployment was performed.

## Current display labels

Responses add optional, nullable labels without a migration or schema-version
change: sessions include `user_full_name`/`user_email`; events include
`actor_full_name`/`actor_email`, `owner_full_name`/`owner_email` and `resource_name`;
saved-work summaries/details include `owner_full_name`/`owner_email`.

These labels are current directory/resource values, fetched in bounded batches
**after pagination**, inside the same read-only repeatable-read transaction.
They do not change counts/order/filters or immutable event/session snapshots.
Only explicit public name/email columns are selected; passwords and private
metadata are never used. The identifiers remain authoritative. Deleted targets
produce null labels and remain consultable by their retained identifiers; system
and anonymous events retain their real actor kind. A prediction event uses its
saved vehicle block's current name when available; unnamed resources remain null.
No business handler, external provider or recalculation is invoked.

Event detail responses also include `references` with current `available` and
`detail_url` values, resolved in the same read-only snapshot. Deleted targets
remain in event history with their original identifiers, but have no detail URL.
Referenced audit events must still be inside the retained history. Repeated run
references are deduplicated; no saved payload or historical event is recreated.
