#!/bin/bash
# Semaphore Bash template: no Terraform invocation, no provider mutation.
set +x
set -eu
unset PYTHONPATH PYTHONHOME
if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' 'Audit unavailable: python3 missing'
    exit 2
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec python3 -I -B terraform-application-audit.py
