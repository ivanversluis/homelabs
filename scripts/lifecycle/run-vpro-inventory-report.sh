#!/usr/bin/env bash
# Run inventory and emit the controller-rendered report without Ansible's debug/JSON wrapper.
# The caller supplies a fresh path inside its private, automatically cleaned-up work directory.
set -euo pipefail

export VPRO_INVENTORY_REPORT_FILE="${1:?Report path required}"
shift

# Preserve the actual Ansible exit status. A report produced just before a
# failed assertion is still useful; print it before the caller cleans up.
rc=0
ansible-playbook "$@" || rc=$?
if [[ -f "$VPRO_INVENTORY_REPORT_FILE" && ! -L "$VPRO_INVENTORY_REPORT_FILE" && -s "$VPRO_INVENTORY_REPORT_FILE" ]]; then
  printf '\n'
  cat -- "$VPRO_INVENTORY_REPORT_FILE"
  printf '\n'
else
  printf '[control-tower] ERROR: vPro inventory did not produce a readable report\n' >&2
  if [[ "$rc" -eq 0 ]]; then
    rc=1
  fi
fi
exit "$rc"
