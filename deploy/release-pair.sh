#!/bin/sh
# Each site command accepts check/apply and fixes its project's host and digests.
set -eu
if [ "$#" != 2 ]; then
  echo "Usage: release-pair.sh FRONTEND_COMMAND BACKEND_COMMAND" >&2
  exit 2
fi
"$1" check
"$2" check
"$2" apply
"$1" apply
