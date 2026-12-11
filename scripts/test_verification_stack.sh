#!/usr/bin/env bash
# Synthetic signup and delivery through the compiled application and a disposable SMTP sink.
set -euo pipefail
backend_root="$(cd "$(dirname "$0")/.." && pwd)"
export VERIFICATION_FRONTEND_ROOT="$(cd "${1:-$backend_root/../frontend}" && pwd)"
export VERIFICATION_TEST_BUNDLE="$(mktemp -d)"
sink="elettra-verification-test-$$-$RANDOM"
cleanup() {
    docker rm -fv "$sink" >/dev/null 2>&1 || true
    rm -rf -- "$VERIFICATION_TEST_BUNDLE"
}
trap cleanup EXIT
cpus="$(python -c 'import os;print(",".join(map(str,sorted(os.sched_getaffinity(0))[:8])))')"
(cd "$VERIFICATION_FRONTEND_ROOT" && VITE_PERSONAL_WORKSPACES_ENABLED=true taskset -c "$cpus" npm run build:local -- --outDir "$VERIFICATION_TEST_BUNDLE" --emptyOutDir)
docker run -d --name "$sink" --cpuset-cpus "$cpus" --read-only --tmpfs /tmp:size=32m \
    -p 127.0.0.1::1025 -p 127.0.0.1::8025 axllent/mailpit:v1.34.0 >/dev/null
smtp_binding="$(docker port "$sink" 1025/tcp)"
web_binding="$(docker port "$sink" 8025/tcp)"
export VERIFICATION_TEST_SMTP_PORT="${smtp_binding##*:}"
export VERIFICATION_TEST_INBOX_PORT="${web_binding##*:}"
bash "$backend_root/scripts/test_supervision_schema.sh" --verification-stack
