#!/bin/sh
# A bound socket is not proof of working DNS. Request the local canary over
# DNS and require the expected A record, not just an nslookup exit code.
set -eu
answer="$(nslookup -type=A -timeout=2 -retry=1 dns-health.pihole.test. 127.0.0.1 2>/dev/null)" || exit 1
printf '%s\n' "$answer" | awk '
  $1 == "Name:" {
    found = ($2 == "dns-health.pihole.test" || $2 == "dns-health.pihole.test.")
  }
  found && $1 == "Address:" && $2 == "192.0.2.1" { ok=1 }
  END { exit !ok }
'
