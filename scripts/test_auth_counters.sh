#!/usr/bin/env bash
# Run only isolated auth regressions, with a disposable local PostgreSQL.
set -euo pipefail

task_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$task_root"
task_python="${task_root}/.venv/bin/python"
task_cpus="$("$task_python" -c 'import os; print(",".join(map(str, sorted(os.sched_getaffinity(0))[:8])))')"
task_container="elettra-auth-counter-tests-$$-${RANDOM}"

cleanup() { docker rm -f "$task_container" >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker run -d --rm --pull=never --name "$task_container" \
  --cpuset-cpus="$task_cpus" \
  --tmpfs /var/lib/postgresql:rw,nosuid,nodev,size=256m \
  -p 127.0.0.1::5432 \
  -e POSTGRES_USER=auth_tests -e POSTGRES_PASSWORD=local-counter-tests \
  -e POSTGRES_DB=elettra_auth_tests postgres:18-alpine >/dev/null

task_ready=false
for ((task_attempt=0; task_attempt<50; task_attempt++)); do
  if docker exec "$task_container" pg_isready -h 127.0.0.1 -U auth_tests -d elettra_auth_tests >/dev/null 2>&1; then
    task_ready=true
    break
  fi
  sleep 0.2
done
if [[ "$task_ready" != true ]]; then
  echo "Disposable auth-counter database did not become ready." >&2
  exit 1
fi
task_binding="$(docker port "$task_container" 5432/tcp)"
task_port="${task_binding##*:}"
export AUTH_COUNTER_TEST_DATABASE_URL="postgresql://auth_tests:local-counter-tests@127.0.0.1:${task_port}/elettra_auth_tests"
export ELETTRA_CONFIG_FILE="${task_root}/config/elettra-config.image.yaml"
export PYTHONPATH="$task_root"
export AUDIT_HASH_KEY="local-separate-audit-test-key-over-32-characters"
export AUDIT_HASH_KEY_VERSION="local-test-v1"

# Fixed test paths: --noconftest must never be used to bypass deployment target
# checks for the general API/database suite. All DB writes here use only the
# temporary database above; other sessions/providers are explicit fakes.
taskset --cpu-list "$task_cpus" "$task_python" -m pytest --noconftest -q \
  tests/auth/test_auth_attempts.py tests/auth/test_auth_attempts_pg.py \
  tests/auth/test_registration_captcha.py tests/auth/test_turnstile.py \
  tests/auth/test_login_captcha.py \
  tests/auth/test_local_turnstile_smoke.py \
  tests/test_runtime_secrets.py
