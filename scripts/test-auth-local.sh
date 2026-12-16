#!/usr/bin/env bash
# Run one group or the local account lifecycle suite, with isolated test data.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root"
group=${1:-all}
case "$group" in
  all|unit|backend|identity|live|recovery|verification|source|bundle|firefox|cloudflare) ;;
  *) echo 'Usage: test-auth-local.sh [all|unit|backend|identity|live|recovery|verification|source|bundle|firefox|cloudflare]' >&2; exit 2 ;;
esac
cpus=$(python3 -c 'import os; print(",".join(map(str, sorted(os.sched_getaffinity(0))[:8])))')
taskset -pc "$cpus" "$$" >/dev/null
mkdir -p test-results
out=$(mktemp -d "$root/test-results/auth-local.XXXXXXXX")
printf 'Risultati: %s\n' "$out"
source_specs=(login-captcha password-recovery password-reset registration-captcha registration-agencies
  verification-completion verification-proof supervisor-session global-supervisor-session)
browser() (
  cd frontend
  local suite=$1
  local specs=("${source_specs[@]}")
  local config=playwright.config.js
  if [[ $suite == e2e ]]; then
    specs+=(turnstile-widget verification-registration register-agency-preview personal-workspaces)
  else
    config=playwright.dist.config.js
    npm run build:local > "$out/build.log" 2>&1
  fi
  local paths=()
  for name in "${specs[@]}"; do paths+=("tests/$suite/$name.spec.js"); done
  local args=(--config "$config" --workers=4 --output "$out/$suite-artifacts" "${paths[@]}")
  npx --no-install playwright test "${args[@]}" --list > "$out/$suite-cases.txt"
  npx --no-install playwright test "${args[@]}"
)
integration() {
  local suite=$1
  local args=()
  if [[ $suite == identity ]]; then
    for spec in tests/test_security_audit.py tests/test_request_size_limit.py tests/test_account_workspace_binding_pg.py tests/test_workspace_removal_api_pg.py; do
      args+=(--backend-test "$spec")
    done
  fi
  if [[ $suite == backend ]]; then
    for spec in backend/tests/auth/test_*.py backend/tests/test_{auth_sessions_pg,global_supervisor_auth_pg,account_transition_pg,verification_accounts_pg,release_configuration,global_supervisor_identity}.py backend/tests/test_email_verification_*.py backend/tests/test_password_recovery_*.py; do
      args+=(--backend-test "${spec#backend/}")
    done
  fi
  backend/.venv/bin/python backend/scripts/test_combined_release.py --suite "${suite/identity/backend}" \
    --backend-image "$(docker inspect -f '{{.Image}}' elettra-local-api)" \
    --frontend-image "$(docker inspect -f '{{.Image}}' elettra-local-frontend)" \
    --output "$out/$suite" "${args[@]}"
}
run_group() {
  case "$1" in
    unit) (cd frontend && node --test --test-concurrency=4 tests/*.test.mjs) ;;
    backend|identity|live|recovery) integration "$1" ;;
    verification) bash backend/scripts/test_verification_stack.sh "$root/frontend" ;;
    source) browser e2e ;;
    bundle) browser dist ;;
    firefox) (
      cd frontend
      export ELETTRA_AUTH_BUNDLE="$out/firefox-dist"
      npm run build:local -- --outDir "$ELETTRA_AUTH_BUNDLE" > "$out/build.log" 2>&1
      args=(--config playwright.auth-firefox.config.js --workers=2 --output "$out/firefox-artifacts")
      npx --no-install playwright test "${args[@]}" --list > "$out/firefox-cases.txt"
      npx --no-install playwright test "${args[@]}"
    ) ;;
    cloudflare)
      node frontend/test-support/development-turnstile-smoke.mjs
      (cd backend && .venv/bin/python -m test_support.turnstile_siteverify_smoke)
      VERIFICATION_LIVE_TURNSTILE=1 bash backend/scripts/test_verification_stack.sh "$root/frontend"
      ;;
  esac
}
groups=("$group")
if [[ $group == all ]]; then groups=(unit backend identity live recovery verification cloudflare source bundle firefox); fi
failed=()
for current in "${groups[@]}"; do
  printf 'Avvio %s (%s/%s.log)\n' "$current" "$out" "$current"
  set +e
  (set -e; run_group "$current") > "$out/$current.log" 2>&1
  result=$?
  set -e
  case "$current" in
    source|bundle|firefox)
      if rg -q 'ECONNREFUSED|Unmocked browser API request:' "$out/$current.log"; then
        printf 'Connessione rifiutata o richiesta API priva di mock nel log di %s\n' "$current" >&2
        result=1
      fi ;;
  esac
  if ((result)); then
    failed+=("$current")
    printf '%s FALLITO\n' "$current" >&2
  else
    printf '%s OK\n' "$current"
  fi
done
if ((${#failed[@]})); then
  printf 'Gruppi da verificare: %s\n' "${failed[*]}" >&2
  exit 1
fi
