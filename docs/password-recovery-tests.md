# Password recovery verification

The password-manager follow-up has a focused gate, without the complete suite:
`bash scripts/test_supervision_schema.sh --password-recovery-context`.
It runs request, confirmation and verified-context tests against an isolated
database with restricted runtime credentials. Context checks cover every role,
null-agency supervision, expiry/replay/invalidation, account changes, unavailable
binding keys/storage, response redaction, unchanged users and unconsumed proofs.

All SQL runs own a disposable loopback database with bounded tmpfs, eight CPU
affinity and automatic cleanup. They never connect to the existing local stack.

```bash
bash scripts/test_supervision_schema.sh --password-recovery-all
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --password-recovery-all
taskset --cpu-list 0-7 .venv/bin/python -m pytest --noconftest -q tests/test_password_recovery_smtp.py
taskset --cpu-list 0-7 .venv/bin/python scripts/test_combined_release.py --suite backend --output /tmp/elettra-recovery-backend-results
```

The focused gates cover both supported PostgreSQL versions. SMTP protocol
verification also runs independently without external credentials. Coverage includes storage/grant/guard
drift, complete original-value preservation through incremental SQL, compatible
disabled pre-017 startup, restricted actual logins, encrypted enqueue, shared
limits, sanitized errors, every role and null-agency supervision, atomic
rollback, concurrent confirmation/claiming, prepared-message crash recovery,
stale lease fencing, unchanged original expiry, invalid/expired/replayed or
key-missing proofs, credential changes and reversions, deleted/recreated users,
bounded preview/apply cleanup and preservation of existing business values.

Password tests exercise exact whitespace, multibyte bcrypt bounds, NUL and
unpaired-surrogate rejection. The SMTP subprocess tests cover verified TLS,
stable redacted provider failure classes, OAuth2 challenge completion, CRLF
message encoding and international mailbox headers. Terminal encrypted
payloads are removed; operational status uses aggregate metadata only.

The complete backend suite runs with the same locked virtualenv packages and
CI database layout inside owned containers. Skips and existing dependency
warnings are reported by pytest and must be distinguished from passed cases.

Frontend source/bundle and actual Mailpit checks are the paired final gate;
see the frontend's `docs/password-recovery.md`. Browser runs require a stable
source tree and no concurrent Docker lifecycle operations, which otherwise
cause Vite reloads or Chromium network-change failures unrelated to the case.

## Final local verification — 2026-12-01

| Gate | Result |
| --- | --- |
| Complete backend, isolated PostgreSQL 18 | 2,353 passed; 74 optional/prerequisite skips. |
| Final request/confirmation/audit APIs | 113 passed on PostgreSQL 18 and 113 on PostgreSQL 16. |
| Monitoring regression after rejection-metric correction | 195 passed. |
| Migration/storage preservation | 140 passed on each supported PostgreSQL version. |
| Recovery adversarial/storage/mail consolidation | 197 passed on each supported PostgreSQL version before the final additional cases. |
| Final configuration/SMTP/startup checks | 48 passed, including four-language encoding and stable Date/Message-ID. |
| Existing real-stack desktop/mobile behavior | 20 passed. |
| Real recovery, API/SQL/worker/Mailpit/compiled frontend | 6 passed; 8 captured messages, synthetic recipients only. |
| Frontend unit/build | 1,142 passed; production build succeeded. |
| Complete source browser run | 1,481 passed, 72 optional skips; one retry-receipt defect found and corrected. |
| Source recovery regression after that isolated correction | All 60 desktop/mobile cases passed, including a deterministic timer regression that failed before the fix. |
| Complete production-bundle browser suite after the correction | All 231 passed. |

The final API gates also cover Unicode-address lookup with database case rules,
same/different-proof simultaneous confirmation, generic audit-failure rollback
and successful-request signals excluded from the rejection metric.

The first complete backend attempt lost its disposable PostgreSQL instance and
was not accepted as a gate. The repeated complete run passed after the harness
bounded WAL/checkpoints, increased its bounded tmpfs allowance and retained
failed-container logs until owned cleanup. The existing application database
was never mounted or targeted.

The full source-browser run exposed a real UI race: a zero-delay retry timer
could overwrite an accepted receipt after a 503 followed by a successful 202.
The fix clears successful-request timers and starts a countdown only for a
positive delay. A paused-clock regression reproduced the defect before the fix;
both recovery source files and the complete compiled suite then passed. The
unaffected full-source cases were not rerun. Expected simulated save/cost
failures in older tests were checked against their fixtures; no unmocked API
proxy refusal or network-change error was accepted.

Existing dependency deprecation warnings and the existing build chunk-size
warning remain visible. Institutional SMTP authentication/delivery cannot be
verified until IT supplies the authorized service configuration. Recovery stays
disabled in the existing local deployment; no production/staging rollout, push
or release was performed.
