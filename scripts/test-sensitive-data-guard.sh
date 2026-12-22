#!/usr/bin/env bash
# Regression checks for the temporary repository-only hook opt-in.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/repo/scripts" "$tmp/repo/.githooks" "$tmp/home"
cp "$root/scripts/check-sensitive-data.sh" "$tmp/repo/scripts/"
cp "$root/.githooks/_lib.sh" "$tmp/repo/.githooks/"
chmod +x "$tmp/repo/scripts/check-sensitive-data.sh"

export HOME="$tmp/home"
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL=/dev/null
unset PRIVATE_PUBLIC_DOMAIN SENSITIVE_PATTERNS ALLOW_MISSING_SENSITIVE_PATTERNS
cd "$tmp/repo"
git init -q

check() {
  local expected="$1" input="$2" opt_in="$3" rc=0 output
  output="$(printf '%s\n' "$input" | ALLOW_MISSING_SENSITIVE_PATTERNS="$opt_in" \
    bash -c '. .githooks/_lib.sh; guard_scan "synthetic test"' 2>&1)" || rc=$?
  if [[ "$rc" != "$expected" ]]; then
    echo "Expected exit $expected, got $rc" >&2
    exit 1
  fi
  if [[ "$opt_in" = 1 && "$expected" = 0 && -z "${PRIVATE_PUBLIC_DOMAIN:-}" ]]; then
    [[ "$output" == *"WARNING:"* ]]
  fi
}

# No patterns: strict by default, permitted only with explicit opt-in.
check 1 'public repository change' ''
check 0 'public repository change' 1

# Patterns available: clean input passes and a match fails even with opt-in.
export PRIVATE_PUBLIC_DOMAIN='synthetic.example.invalid'
check 0 'public repository change' ''
check 1 'SYNTHETIC.EXAMPLE.INVALID' ''
check 1 'SYNTHETIC.EXAMPLE.INVALID' 1

# Unexpected checker errors must not be treated as missing-pattern errors.
printf '#!/usr/bin/env bash\nexit 2\n' > scripts/check-sensitive-data.sh
check 1 'public repository change' 1

echo 'Private-value guard hook regression checks passed.'
