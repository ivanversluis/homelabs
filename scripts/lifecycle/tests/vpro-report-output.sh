#!/usr/bin/env bash
# Verify the controller output wrapper emits report text and preserves exit status.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WRAPPER="$HERE/../run-vpro-inventory-report.sh"
DIR="$(mktemp -d)"
trap 'rm -rf "$DIR"' EXIT
mkdir "$DIR/bin"
cat > "$DIR/bin/ansible-playbook" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == playbooks/98-vpro-inventory.yml ]]
[[ "$2" == --limit && "$3" == k8s-master01 ]]
printf 'PLAY RECAP\n'
if [[ "$MOCK_REPORT" == yes ]]; then
  printf 'INTEL vPro / AMT INVENTORY\nk8s-master01  MATCH\n' > "$VPRO_INVENTORY_REPORT_FILE"
fi
exit "$MOCK_RC"
STUB
chmod 700 "$DIR/bin/ansible-playbook"
export PATH="$DIR/bin:$PATH"

check() {
  local expected="$1" actual=0
  export MOCK_REPORT="$2" MOCK_RC="$3"
  rm -f "$DIR/report.txt"
  bash "$WRAPPER" "$DIR/report.txt" playbooks/98-vpro-inventory.yml --limit k8s-master01 > "$DIR/stdout" 2> "$DIR/stderr" || actual=$?
  [[ "$actual" == "$expected" ]]
  if [[ "$MOCK_REPORT" == yes ]]; then
    grep -Fxq 'INTEL vPro / AMT INVENTORY' "$DIR/stdout"
    grep -Fxq 'k8s-master01  MATCH' "$DIR/stdout"
    [[ ! -s "$DIR/stderr" ]]
  else
    grep -q 'did not produce a readable report' "$DIR/stderr"
  fi
}

check 0 yes 0
check 2 yes 2
check 1 no 0
check 4 no 4
printf 'Four vPro report wrapper cases passed\n'
