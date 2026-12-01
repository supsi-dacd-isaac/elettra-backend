# Password recovery verification

All SQL runs own a disposable loopback database with bounded tmpfs, eight CPU
affinity and automatic cleanup. They never connect to the existing local stack.

```bash
bash scripts/test_supervision_schema.sh --password-recovery-all
SUPERVISION_TEST_POSTGRES_IMAGE=postgres:16-alpine bash scripts/test_supervision_schema.sh --password-recovery-all
taskset --cpu-list 0-7 .venv/bin/python -m pytest --noconftest -q tests/test_password_recovery_smtp.py
taskset --cpu-list 0-7 .venv/bin/python scripts/test_combined_release.py --suite backend --output /tmp/elettra-recovery-backend-results
```

The focused gate has 197 cases on each supported PostgreSQL version. SMTP
protocol verification adds 11 tests. Coverage includes storage/grant/guard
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
