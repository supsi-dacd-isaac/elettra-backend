#!/usr/bin/env bash
# Fixed, isolated test paths only; never connect to an application deployment.
set -euo pipefail

task_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$task_root"
task_python="${task_root}/.venv/bin/python"
task_cpus="$("$task_python" -c 'import os; print(",".join(map(str, sorted(os.sched_getaffinity(0))[:8])))')"
task_container="elettra-supervision-schema-tests-$$-${RANDOM}"
task_image="${SUPERVISION_TEST_POSTGRES_IMAGE:-postgres:18-alpine}"
task_tests=(tests/test_supervision_schema_pg.py tests/test_supervision_schema_runtime.py)
task_legacy_root=""
case "${1:-}" in
  '') ;;
  --workspace-removal-api) task_tests=(tests/test_workspace_removal_api_pg.py tests/test_workspace_removal_pg.py
    tests/test_account_workspace_binding_pg.py
    tests/test_supervision_schema_pg.py::test_fresh_init_and_incremental_migration_have_matching_schema
    tests/test_supervision_schema_pg.py::test_canonical_dump_regeneration_preserves_migration_blocks
    tests/test_password_recovery_mail_pg.py::test_worker_uses_restricted_login_and_erases_sent_payload_without_changing_account) ;;
  --workspace-removal) task_tests=(tests/test_workspace_removal_pg.py tests/test_supervision_schema_pg.py::test_fresh_init_and_incremental_migration_have_matching_schema tests/test_supervision_schema_pg.py::test_canonical_dump_regeneration_preserves_migration_blocks) ;;
  --account-binding) task_tests=(tests/test_account_workspace_binding_pg.py) ;;
  --account-transition) task_tests=(tests/test_account_transition_pg.py) ;;
  --verification-stack) task_tests=(tests/verification_stack.py) ;;
  --verification-accounts) task_tests=(tests/test_verification_accounts_pg.py) ;;
  --workspace-preflight) task_tests=(tests/test_workspace_preflight.py tests/test_workspace_preflight_pg.py tests/test_docker_context.py) ;;
  --workspace-legacy-main) task_tests=(tests/test_workspace_backfill_compat_pg.py) ;;
  --workspace-runtime) task_tests=(tests/test_workspace_api_pg.py tests/test_workspace_simulations_pg.py
    tests/test_optimization_process.py tests/test_yearly_prediction_batch.py tests/test_yearly_weather_depots.py
    tests/test_supervision_privacy.py) ;;
  --workspace-backfill) task_tests=(tests/test_workspace_backfill_pg.py tests/test_workspace_backfill_compat_pg.py) ;;
  --workspaces) task_tests+=(tests/test_workspace_removal_api_pg.py tests/test_workspace_removal_pg.py tests/test_workspace_api_pg.py tests/test_workspace_simulations_pg.py tests/test_workspace_backfill_pg.py tests/test_workspace_backfill_compat_pg.py tests/test_workspace_storage_pg.py tests/test_workspace_storage_runtime.py tests/test_workspace_preflight.py tests/test_workspace_preflight_pg.py tests/test_email_verification_storage_pg.py tests/test_email_verification_storage_runtime.py tests/test_docker_context.py) ;;
  --email-verification-mail) task_tests+=(tests/test_email_verification_storage_pg.py tests/test_email_verification_storage_runtime.py tests/test_email_verification_mail.py tests/test_email_verification_mail_pg.py tests/test_password_recovery_mail.py tests/test_password_recovery_mail_pg.py tests/test_password_recovery_smtp.py tests/test_docker_context.py) ;;
  --email-verification) task_tests+=(tests/test_email_verification_storage_pg.py tests/test_email_verification_storage_runtime.py tests/test_password_recovery_storage_pg.py tests/test_password_recovery_storage_runtime.py tests/test_global_supervisor_schema_pg.py tests/test_docker_context.py) ;;
  --agency-options) task_tests=(tests/test_supervision_agency_options_pg.py tests/test_supervisor_authorization.py) ;;
  --public-agencies) task_tests=(tests/test_public_agency_reads.py tests/test_public_agency_api_pg.py tests/test_supervision_agency_options_pg.py tests/test_supervisor_authorization.py) ;;
  --api) task_tests+=(tests/test_supervision_api_pg.py tests/test_supervision_privacy.py tests/test_supervisor_authorization.py) ;;
  --work) task_tests+=(tests/test_work_audit_pg.py tests/test_work_audit_http_pg.py) ;;
  --authorization) task_tests+=(tests/test_supervisor_authorization.py tests/test_supervisor_provisioning_pg.py tests/test_supervisor_cli.py tests/auth/test_role_authorization_contract.py) ;;
  --sessions) task_tests+=(tests/test_supervisor_authorization.py tests/test_supervisor_provisioning_pg.py tests/test_supervisor_cli.py tests/auth/test_role_authorization_contract.py tests/test_auth_sessions_pg.py tests/test_security_audit.py) ;;
  --global-provisioning) task_tests+=(tests/test_global_supervisor_provisioning_pg.py tests/test_supervisor_provisioning_pg.py tests/test_supervisor_cli.py tests/test_supervision_privacy.py tests/test_auth_sessions_pg.py) ;;
  --global-api) task_tests+=(tests/test_global_supervisor_monitoring_pg.py tests/test_global_supervisor_monitoring.py tests/test_supervision_api_pg.py tests/test_supervision_privacy.py tests/test_global_supervisor_provisioning_pg.py) ;;
  --global-auth) task_tests+=(tests/test_global_supervisor_identity.py tests/test_global_supervisor_auth_pg.py tests/test_auth_sessions_pg.py tests/test_supervisor_authorization.py tests/test_security_audit.py) ;;
  --global) task_tests+=(tests/test_global_supervisor_schema_pg.py tests/test_global_supervisor_copy.py tests/test_docker_context.py) ;;
  --password-recovery) task_tests+=(tests/test_password_recovery_storage_pg.py tests/test_password_recovery_storage_runtime.py tests/test_global_supervisor_schema_pg.py) ;;
  --password-recovery-mail) task_tests+=(tests/test_password_recovery_mail.py tests/test_password_recovery_mail_pg.py) ;;
  --password-recovery-api) task_tests+=(tests/test_password_recovery_api_pg.py tests/test_password_recovery_confirm_pg.py tests/test_password_recovery_audit_pg.py tests/test_supervision_privacy.py) ;;
  --password-recovery-context) task_tests=(tests/test_password_recovery_api_pg.py tests/test_password_recovery_confirm_pg.py tests/test_password_recovery_context_pg.py) ;;
  --password-recovery-all) task_tests+=(tests/test_password_recovery_storage_pg.py tests/test_password_recovery_storage_runtime.py tests/test_password_recovery_mail.py tests/test_password_recovery_mail_pg.py tests/test_password_recovery_api_pg.py tests/test_password_recovery_confirm_pg.py tests/test_password_recovery_audit_pg.py tests/test_password_recovery_adversarial_pg.py tests/test_supervision_privacy.py) ;;
  --cleanup) task_tests+=(tests/test_supervision_cleanup_pg.py tests/test_supervision_cleanup_cli.py tests/test_supervision_history_coverage.py) ;;
  *) echo 'Usage: test_supervision_schema.sh [--workspace-removal-api|--workspace-removal|--account-binding|--account-transition|--verification-stack|--verification-accounts|--workspace-runtime|--workspace-legacy-main|--workspace-backfill|--workspace-preflight|--workspaces|--email-verification-mail|--email-verification|--agency-options|--public-agencies|--authorization|--sessions|--work|--api|--cleanup|--global|--global-auth|--global-provisioning|--global-api|--password-recovery|--password-recovery-mail|--password-recovery-api|--password-recovery-all]' >&2; exit 1 ;;
esac
if [[ "$#" -gt 1 ]]; then echo 'Only one fixed test mode is accepted.' >&2; exit 1; fi
case "$task_image" in
  postgres:16-alpine) task_data_path='/var/lib/postgresql/data' ;;
  postgres:18-alpine) task_data_path='/var/lib/postgresql' ;;
  *) echo 'Use cached postgres:16-alpine or postgres:18-alpine for schema tests.' >&2; exit 1 ;;
esac
cleanup() {
  task_exit=$?
  if [[ "$task_exit" -ne 0 ]]; then docker logs "$task_container" >&2 || true; fi
  docker rm -f "$task_container" >/dev/null 2>&1 || true
  if [[ -n "$task_legacy_root" ]]; then rm -rf -- "$task_legacy_root"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker run -d --rm --pull=never --name "$task_container" \
  --cpuset-cpus="$task_cpus" \
  --tmpfs "${task_data_path}:rw,nosuid,nodev,size=512m" \
  -p 127.0.0.1::5432 \
  -e POSTGRES_USER=supervision_tests -e POSTGRES_PASSWORD=local-supervision-tests \
  -e POSTGRES_DB=elettra_supervision_tests "$task_image" >/dev/null
docker inspect "$task_container" --format '{"tmpfs":{{json .HostConfig.Tmpfs}},"mounts":{{json .Mounts}}}' | "$task_python" -c '
import json, sys
layout = json.load(sys.stdin)
assert "size=512m" in layout["tmpfs"].get(sys.argv[1], ""), "Disposable PostgreSQL data must use the bounded tmpfs"
assert not any(m["Type"] == "volume" for m in layout["mounts"]), "Unexpected anonymous PostgreSQL data volume"
print("Disposable PostgreSQL data mount verified: bounded tmpfs")
' "$task_data_path"
docker exec "$task_container" awk -v expected="$task_data_path" \
  '$2 == expected && $3 == "tmpfs" { found=1 } END { exit !found }' /proc/mounts
task_ready=false
for ((task_attempt=0; task_attempt<50; task_attempt++)); do
  if docker exec "$task_container" pg_isready -h 127.0.0.1 -U supervision_tests -d elettra_supervision_tests >/dev/null 2>&1; then
    task_ready=true
    break
  fi
  sleep 0.2
done
if [[ "$task_ready" != true ]]; then
  echo 'Disposable supervision database did not become ready.' >&2
  exit 1
fi
task_binding="$(docker port "$task_container" 5432/tcp)"
task_port="${task_binding##*:}"
export SUPERVISION_TEST_DATABASE_URL="postgresql://supervision_tests:local-supervision-tests@127.0.0.1:${task_port}/elettra_supervision_tests"
export ELETTRA_CONFIG_FILE="${task_root}/config/elettra-config.image.yaml"
export PYTHONPATH="$task_root"
export AUDIT_HASH_KEY="local-separate-audit-test-key-over-32-characters"
export AUDIT_HASH_KEY_VERSION="local-test-v1"
if [[ "${1:-}" == "--workspace-legacy-main" ]]; then
  # Execute the pre-workspace HTTP/auth code itself. Only the SQL and backfill
  # subprocess use the new checkout. The source archive contains no .env files.
  task_legacy_root="$(mktemp -d)"
  git archive eb1d11a13f43bc1c68527f29602a634a25676cc0 app main.py tests test_support config db simulation elettra_core docs | tar -x -C "$task_legacy_root"
  cp tests/test_workspace_backfill_compat_pg.py "$task_legacy_root/tests/"
  cd "$task_legacy_root"
  export PYTHONPATH="$task_legacy_root"
  export ELETTRA_CONFIG_FILE="$task_legacy_root/config/elettra-config.image.yaml"
  export WORKSPACE_BACKFILL_TOOL_ROOT="$task_root"
fi
# --noconftest is restricted to these files: they guard their own disposable
# DSN or fake all runtime dependencies and never load deployment configuration.
taskset --cpu-list "$task_cpus" "$task_python" -m pytest --noconftest -q \
  "${task_tests[@]}"
