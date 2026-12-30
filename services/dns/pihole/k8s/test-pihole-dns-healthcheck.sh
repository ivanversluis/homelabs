#!/usr/bin/env bash
# Synthetic nslookup fixture: no live DNS or cluster access.
set -euo pipefail
probe="$(dirname "$0")/pihole-dns-healthcheck.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/nslookup" <<'STUB'
#!/bin/sh
[ "$*" = "-type=A -timeout=2 -retry=1 dns-health.pihole.test. 127.0.0.1" ] || exit 99
printf '%s\n' "$DNS_OUTPUT"
exit "${DNS_EXIT:-0}"
STUB
chmod +x "$tmp/nslookup"
export PATH="$tmp:$PATH"

header=$'Server: 127.0.0.1\nAddress: 127.0.0.1#53\n'
check() {
  local expected="$1" result=0
  DNS_OUTPUT="$2" DNS_EXIT="${3:-0}" sh "$probe" || result=$?
  if [[ "$expected" == pass ]]; then
    [[ "$result" == 0 ]]
  else
    [[ "$result" != 0 ]]
  fi
}
check pass "$header"$'\nName: dns-health.pihole.test\nAddress: 192.0.2.1'
check fail "$header"$'\n** server can\047t find dns-health.pihole.test: SERVFAIL'
check fail "$header"$'\nName: dns-health.pihole.test\nAddress: 192.0.2.2'
check fail "$header"$'\nName: wrong.test\nAddress: 192.0.2.1'
check fail "$header" 1
check fail "$header"$'\nName: dns-health.pihole.test'
check fail 'timeout' 1
echo 'PASS: local DNS canary checks answer, address and failures'
