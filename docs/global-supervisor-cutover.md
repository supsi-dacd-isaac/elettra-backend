# Global-supervisor coordinated cutover (follow-up step 8)

Use this procedure after the [final verification gate](global-supervisor-verification.md).
It supersedes the agency-required supervisor assumptions in the original
[CAPTCHA/supervision activation runbook](captcha-supervision-rollout.md).
Session authentication is already active: do not reactivate it, rotate JWT keys,
reset history floors or invalidate unrelated users' sessions.

This follow-up keeps both repositories on `codex/captcha-monitoring-supervisor`.
Local installation and release publication are separate operations. Do not tag,
push, publish images or update staging/production as part of the local cutover.

## Prepare and freeze the actual source

Refresh repository refs/tags and verify the source pair, test evidence, cached
runtime identities and effective model/core identity. Inspect running container
Compose labels, actual ports and volume ownership. The local target is the
`elettra-local` project: frontend `127.0.0.1:55558`, API `127.0.0.1:9005`, PostgreSQL
18 `127.0.0.1:9004`. Other PostgreSQL installations are not this target.

Prepare local images from the reviewed source/build, without secrets or developer
artifacts. Verify all frontend asset hashes, the executable runtime-config script,
backend core-tree identity and packaged migration/final-enforcement SQL. Preserve
the configured scientific/model release identity; an API application commit is
not a replacement for the configured core-source commit. Resolve Compose into
private evidence and compare application environment values with the running
containers before recreation. Keep existing credentials and runtime policy.

Finish accepted simulation work, stop traffic and gracefully drain every backend
replica and background writer, including the elevation worker. Verify no pending
or running simulation jobs will be reclassified by restart recovery. Keep
retention one-offs/timers stopped and verify no other database client is writing.
Do not run destructive test fixtures or initialization against this database.

With writers stopped, capture a consistent, read-only full typed database
manifest, schema/role/extension/privilege inventory and sequence/large-object
state. Take a fresh custom-format backup plus protected configuration/role
backups. Files containing credentials or data belong outside Git, in a mode-0700
directory with private files. Preserve the original database volume and images.

Restore that exact backup into the guarded disposable copy and run:

```bash
.venv/bin/python scripts/test_global_supervisor_copy.py \
  --backup '<fresh-protected-backup>' --output '<new-private-evidence-directory>' \
  --convert-user '<verified-existing-supervisor-uuid>' --enforce-global
```

Compare the restored contents with the frozen source manifest, accounting
explicitly for the copy's deliberately different migration owner. Migration,
conversion, final-constraint repetition and every typed table must pass. Keep the
source frozen between this gate and the actual cutover.

## Expand, convert, enforce and compare

Apply only `db/migrations/016_global_supervisor_storage.sql` using the verified
migration owner. Compare all original columns, full row contents, relationships,
sequences and large objects with the frozen baseline. The new provenance table
must be empty and every historical `role_at_login` must still be null. Expansion
has no permitted original-data delta.

Verify the exact existing supervisor UUID/email and old affiliation. Run the
[real operator workflow](global-supervisor-provisioning.md) with explicit owner
credentials supplied securely, the exact UUID, role `supervisor` and an auditable
cutover reason. Do not supply an agency, reset a password or create a replacement
identity. Inventory consistently derived saved-work contexts before conversion.

The only permitted conversion changes are the target's current affiliation
(and role only if promotion is explicitly intended), ending its outstanding
sessions, new operation-scoped transition/revocation events and immutable
provenance required to preserve derived work attribution. Existing UUID,
password hash, creation time, other account fields, other users/sessions and all
business payloads/history remain unchanged. Verify every row in the affected
tables too; excluding whole tables from comparison is insufficient.

Verify operator repetition is a no-op, then apply the owner-only final constraint
on one explicitly acknowledged connection:

```bash
PGSERVICE=elettra-release-owner psql -v ON_ERROR_STOP=1 \
  -c "SET elettra.global_supervisors_ack='enforce-global-supervisors'" \
  -f ops/enforce_global_supervisors.sql
```

Verify the validated `users_global_supervisor_check`, repeat enforcement and
compare every table again: enforcement permits no additional data change.
Ordinary users must retain valid agency foreign keys. Preserve unknown historical
contexts and all original session/event snapshots; never backfill historical
login roles from current profiles. Complete these comparisons before startup,
login or inspection legitimately appends new observations.

Unexpected data loss, alteration or attribution loss blocks startup. Keep writers
stopped, retain failure evidence and investigate. Do not repair/recompute saved
work, invent agencies, reset activation or restore over a running database to
make checks pass. An old agency-required application pair is not a compatible
rollback for a converted global account. Prefer a compatible forward fix; any
restore requires its own reviewed, traffic-stopped recovery procedure that does
not silently discard later writes.

## Start the compatible local pair and verify

Use the owning project with the existing configuration files plus the local
image override. `--no-deps` prevents database restore/bootstrap services from
being started accidentally. Start the backend first and wait for health, then
the frontend. The local backend retains its existing source bind and one worker
without reload; official immutable release-image checks remain separate.

```bash
docker compose --project-name elettra-local \
  --env-file .env --env-file .env.supervision.local \
  -f compose.yml -f compose.captcha.local -f compose.supervision.local \
  -f compose.global-supervisor.local up -d --no-deps backend
# Verify backend health before the equivalent frontend-only up command.
```

Verify the old supervisor token is rejected, then sign in with the unchanged
password. `/auth/me` must show `supervisor` and SQL-null affiliation. New login
snapshots carry supervisor role and two null agency fields. Check real global
header/profile, no account-agency lookup, four languages, current users/sessions,
agency filters, saved inputs/results/references and explicit read-only boundaries.
Use existing saved work; never submit calculations or repair missing references.

Account for new session/audit/attempt-counter observations separately. Compare
all business/state/provenance tables and unchanged user rows with the verified
pre-start state. Check both service health endpoints and absence of unexpected
API/network errors. Resume the previously running elevation worker only after
the final conservation comparison. Keep retention scheduling unchanged.

The converted supervisor must sign in again; other users retain their existing
accounts, affiliations, saved work and session binding. Preserve protected
credentials without printing them in logs or documentation.

## Local execution evidence

Completed locally on 2026-11-29 after step-7 commits backend `2f26623` and frontend
`54a1cce`. The application implementations are backend `010eeca` and frontend
`a9e6e7b`; subsequent step-7/8 commits add verification and operational records.
Both repositories remain on the dedicated branch. Local runtime images are:

| Component | Local tag | Verified image ID |
| --- | --- | --- |
| Backend | `elettra-backend-local:global-supervisor-010eeca` | `sha256:d741c4e910ae73d344273eac2e5190af0ce0d9fcd8a417975f063e87f120fed1` |
| Frontend | `elettra-frontend-local:global-supervisor-a9e6e7b` | `sha256:4c0173bdaa38569cbbe0c6c4103aada955a2fde901defbf8d3f1f06a2cccb990` |

The fresh 1,250,995,819-byte custom backup was actually restored, and its full
typed contents matched the frozen source: **31 tables / 20,961,242 rows**, 31
foreign keys, no sequences and no large objects. Migration/conversion/finalization
and repetition passed on the copy before the original was changed. The live
comparison then checked **all 32 expanded-schema tables** before any startup.

The exact live delta was `super@supsi.ch`'s current affiliation becoming SQL null,
one outstanding session being revoked and two new operation-scoped audit events.
No previous history or business row was deleted, reassigned or recomputed.
Password hash, UUID, creation time and all other account fields were preserved.
The target had no owned saved work and needed zero provenance rows; the populated
preservation cases are covered by step-7 tests. Operator repetition was a no-op;
final enforcement was validated twice without additional data change. Original
database roles/password hashes, memberships and table/column privileges also
matched their protected pre-cutover digests.

Only backend/frontend were recreated. The PostgreSQL container/volume, existing
JWT/audit credentials, scientific/core release identity, ordinary users and their
sessions were retained. The idle elevation worker was stopped with the existing
120-second deadline (no processing jobs before or after stopping), then resumed
using its original container/image after the conservation checks. Its readiness
was checked against its configured five-minute startup period and health budget;
the initial 90-second observation limit was too short. Resuming it also reran the
existing idempotent MinIO worker-identity bootstrap; no object removal or DB
restore/bootstrap service was invoked. Retention scheduling remains unchanged.

The real local UI/API checks passed: unchanged-password login, old-token rejection,
global header/profile, four languages at 320 pixels, independent real-agency
filters, new global login/actor snapshots, operational API refusal and logout
replay rejection. Public saved inputs/results/references for **nine existing
resource kinds** matched their pre-cutover fingerprints. No business mutation or
calculation was submitted. Final typed comparisons preserved all business/user/
state/provenance tables and every pre-existing audit/session row, separately
accounting for normal new authentication/inspection observations. Mobile visual
QA also verified initial 320-pixel rendering and desktop/mobile resizing after
drawer transitions settled. Backend, frontend, database and worker are healthy.

Protected evidence remains outside Git under the directory referenced by
`infra/global-supervisor-cutover-path.local`: backup/schema/role/config copies,
source and restored-copy manifests, `step8-database-verification.json`,
`security-before.json`/`security-after.json`,
`step8-local-browser-verification.json`, `step8-post-start-conservation.json`,
`step8-mobile-visual-verification.json` and
`step8-local-deployment-verification.json`. The initial transient screenshot and
short readiness observation are retained alongside their passing final checks.
Credential-file affiliation metadata was updated without changing the password.

Step 8 is complete. **Stop here:** no push, tag, release, version bump, staging or
production update was performed. The combined CAPTCHA/monitoring release is later.
