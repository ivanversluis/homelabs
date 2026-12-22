#!/usr/bin/env bash
# Caller provides a fresh path inside its private per-run working directory.
set -euo pipefail
export FIRMWARE_INVENTORY_REPORT_FILE="${1:?Report path required}"
shift
rc=0
ansible-playbook "$@" || rc=$?
if [[ -f "$FIRMWARE_INVENTORY_REPORT_FILE" && ! -L "$FIRMWARE_INVENTORY_REPORT_FILE" && -s "$FIRMWARE_INVENTORY_REPORT_FILE" ]]; then
  printf '\n'
  cat -- "$FIRMWARE_INVENTORY_REPORT_FILE"
  printf '\n'
else
  printf '[control-tower] ERROR: firmware inventory did not produce a readable report\n' >&2
  if [[ "$rc" -eq 0 ]]; then
    rc=1
  fi
fi
exit "$rc"
