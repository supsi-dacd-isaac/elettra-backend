# Global-supervisor final verification (follow-up step 7)

This gate verifies the combined CAPTCHA, monitoring and agency-independent
supervisor implementation on `codex/captcha-monitoring-supervisor`. It does not
publish a release. The coordinated local cutover is the separate step 8.

The permanent PostgreSQL monitoring regression now checks both expansion and
finalized schemas. After real operator conversion it applies the final constraint
twice, compares every table's full typed contents, foreign keys, sequences and
large objects, and then verifies saved-work payloads, historical attribution,
agency filters and recorded-context precedence through the real API.

The restore-only runner accepts `--enforce-global` with an explicit
`--convert-user`. It restores an explicit protected backup into its own disposable
PostgreSQL, verifies migration/repetition and exact conversion deltas, and then
applies/repeats the final constraint. Its final full typed comparison permits no
additional data change. Existing affiliated supervisors cause enforcement to
fail; it never silently converts additional accounts. A permanent CLI guard
rejects finalization without an explicit copied target before creating evidence.

```bash
.venv/bin/python scripts/test_global_supervisor_copy.py \
  --backup '<protected-custom-format-backup>' \
  --output '<new-private-evidence-directory>' \
  --convert-user '<exact-copied-supervisor-uuid>' --enforce-global
```

The frontend pagination and production-bundle fixtures additionally require the
verified account-agency label to appear. A missing or late agency mock can no
longer produce a passing operational page while session verification fails.
Both paginated operational lists install the affiliation fixture before their
setup navigation. Global profile checks cover all four languages at 320 pixels.
The deterministic version response and unmocked-API guard remain enabled; the
final browser gate rejects unmocked-request and connection/network-error logs
even when individual assertions pass.

The fixed PostgreSQL runner mounts bounded temporary data at the actual image
directory (`/var/lib/postgresql/data` for 16, `/var/lib/postgresql` for 18).
Before any SQL tests, it verifies Docker's declared 512 MiB limit, the effective
tmpfs in `/proc/mounts`, and absence of anonymous data volumes. PostgreSQL 16's
image-declared child volume must not hide a temporary mount of its parent.

Run Docker-backed suites before source/bundle browser suites, with at most eight
allowed logical CPUs and the default four source-browser workers. Preserve
complete logs, unexpected-request checks and all optional-skip explanations.
Use a consistent fresh backup and stop every application/worker/retention writer
for the cutover baseline; restore rehearsal never connects to that source.

## Final software gates (2026-11-29)

- Complete isolated backend: **2,199 passed, 74 skipped, five dependency warnings**.
  Skips require explicitly configured private/scientific/provider datasets.
- PostgreSQL 16, final bounded-storage runner: **116** migration/copy/guard,
  **382** authentication and **179** monitoring/provisioning cases passed.
  PostgreSQL 18's final runner also passed **116** migration/copy/guard cases;
  the full backend gate exercised the other PostgreSQL suites on 18.
- Real compiled-frontend/API/PostgreSQL/MinIO desktop/mobile integration:
  **20 passed**, including global identity, preserved saved work and full
  business/state/provenance-table fingerprints.
- Frontend: **1,136 unit tests**, the production build, **1,404 source browser
  tests** and **191 compiled-bundle tests** passed. The 72 skipped browser cases
  are optional guide-image captures. The existing build chunk-size warning remains.
  Source and bundle completed with the default four workers, no unmocked API or
  connection/network errors and no automatic retries or relaxed assertions.

Earlier evidence is retained: the first combined runner could not start its live
phase because `nginx:alpine` was not cached; the successful live run explicitly
used the existing cached frontend runtime. Initial mount-guard probes were
corrected to use Docker's tmpfs metadata and the actual `/proc/mounts` view.
An initial source run was deliberately interrupted after detecting two omitted
agency mocks; the fixture was corrected and the entire source suite restarted.
The results above describe the passing final runs.

Ignored frontend evidence is under `logs/global-supervisor-step7-*`: the full
backend run is in `combined-20261129/backend-pytest.log`, real integration in
`live-20261129/browser.log`, final SQL runs in `pg16-*-final-runner.log` and
`pg18-global-final-runner.log`, and frontend results in `unit.log`, `build.log`,
`browser.log`, `dist.log` and `browser-gate.log` with that same prefix.

## Frozen-source restoration and complete preservation

With local application/worker writers stopped, the fresh protected backup was
restored into the owned isolated PostgreSQL 18 copy. The frozen source contained
**31 tables / 20,961,242 rows**, 31 foreign keys, no sequences and no large objects.
Every original typed table stream and relationship matched the restored baseline.

Migration 016 and repetition preserved every original value. The subsequent
operator conversion/repetition checked **all 32 expanded-schema tables**,
including other rows in each changed table. Its exact delta was the existing
supervisor's `company_id` becoming null, one outstanding session ending and two
new operation-scoped events. Password hash, UUID, creation time, other account
fields, all business payloads and all previous history were preserved. This
target had no owned saved work, so zero provenance rows were needed; populated
eight-resource preservation is additionally covered by the permanent PostgreSQL
fixtures and the real integration's preserved annual analysis.

Final enforcement was validated and repeated without any additional data change.
The restored copy was removed through its ownership guard. The source database
was not migrated or converted by this rehearsal. Protected evidence is under the
directory referenced by `infra/global-supervisor-cutover-path.local`, outside Git:
`source-before.json`, `backup-metadata.json`, `restored-copy-final/`,
`step7-restored-source-comparison.json`, `security-before.json` and image/config
inventories. Password/data backups remain private; manifests retain digests.

This completes step 7. Step 8 must compare this same frozen source before/after
its actual migration and operator action, before startup or smoke checks
legitimately append session/audit/presence observations.
