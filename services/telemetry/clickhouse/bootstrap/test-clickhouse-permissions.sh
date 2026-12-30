#!/usr/bin/env bash
# Synthetic permissions test: no Vault, Kubernetes or real telemetry access.
set -euo pipefail
set +x
umask 077
case "${1:-}" in
  ""|--static-only) ;;
  *) echo "Usage: $0 [--static-only]" >&2; exit 2 ;;
esac
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
container=""
cleanup() {
  if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null 2>&1 || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
trap 'echo "Permission test failed at line $LINENO" >&2' ERR
export TEST_MIGRATOR="$(openssl rand -hex 32)"
export TEST_WRITER="$(openssl rand -hex 32)"
export TEST_READER="$(openssl rand -hex 32)"

# Render the actual ESO literal XML with equivalent SHA-256 hashes, using only
# test-generated passwords. Reject missing/extra writer grants before runtime.
python3 - "$base/bootstrap/clickhouse-externalsecrets.yaml" "$tmp/users.xml" <<'PY'
import hashlib
import os
import pathlib
import re
import sys
import textwrap
import xml.etree.ElementTree as ET

manifest = pathlib.Path(sys.argv[1]).read_text()
match = re.search(r"(?m)^( +)users\.xml: \|\n((?:\1  [^\n]*\n)+)", manifest)
if match is None:
    raise SystemExit("Cannot extract ESO users.xml literal block")
xml = textwrap.dedent(match.group(2))
for role in ("migrator", "writer", "reader"):
    template = "{{ ." + role + " | sha256sum }}"
    if xml.count(template) != 1:
        raise SystemExit(f"Unexpected {role} hash template")
    digest = hashlib.sha256(os.environ["TEST_" + role.upper()].encode()).hexdigest()
    xml = xml.replace(template, digest)
root = ET.fromstring(xml)
writer = root.find("./users/ntc_writer")
if writer is None:
    raise SystemExit("Missing ntc_writer")
grants = writer.find("grants")
tables = ("dns_queries", "source_health", "address_bindings", "interface_observations",
          "link_observations", "network_flows")
expected = ["GRANT INSERT ON network_telemetry." + table for table in tables]
# No extra queries or roles that could grant access indirectly.
if (grants is None or [q.tag for q in grants] != ["query"] * len(expected)
        or [(q.text or "").strip() for q in grants] != expected
        or writer.find("roles") is not None
        or writer.find("access_management") is not None):
    raise SystemExit("Writer must have exactly the six explicit table INSERT grants")
pathlib.Path(sys.argv[2]).write_text(xml)
print("PASS: actual ESO template declares explicit table-scoped INSERT-only writer")
PY
if [[ "${1:-}" == --static-only ]]; then exit 0; fi

# Use the same immutable image as the deployment, not a separately chosen tag.
image="$(awk '$1 == "image:" {print $2}' "$base/server/clickhouse-deployment.yaml")"
[[ "$image" =~ ^clickhouse/clickhouse-server:[^@]+@sha256:[0-9a-f]{64}$ ]]
command -v docker >/dev/null
command -v curl >/dev/null

mkdir "$tmp/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 \
  -subj '/CN=localhost' -addext 'subjectAltName=DNS:localhost' \
  -keyout "$tmp/tls/tls.key" -out "$tmp/tls/tls.crt" 2>/dev/null
# Synthetic fixtures are readable by the container's non-root UID only through
# the bind mounts; the containing host temp directory remains private (0700).
chmod 755 "$tmp/tls"
chmod 644 "$tmp/users.xml" "$tmp/tls/"*
container="$(docker run -d --user 101:101 --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint clickhouse-server \
  -p 127.0.0.1::8443 \
  --mount "type=bind,src=$base/server/clickhouse-server.xml,dst=/etc/clickhouse-server/config.d/99-ntc.xml,readonly" \
  --mount "type=bind,src=$tmp/users.xml,dst=/etc/clickhouse-server/users.d/99-ntc.xml,readonly" \
  --mount "type=bind,src=$tmp/tls,dst=/etc/clickhouse-tls,readonly" \
  "$image" --config-file=/etc/clickhouse-server/config.xml)"
port="$(docker port "$container" 8443/tcp | awk -F: 'NR == 1 {print $NF}')"
[[ "$port" =~ ^[0-9]+$ ]]
url="https://localhost:$port/"
query() {
  local user="$1" password="$2" sql="$3"
  local status
  status="$(curl --silent --show-error --max-time 10 \
    --cacert "$tmp/tls/tls.crt" --user "$user:$password" \
    --output "$tmp/query-body" --write-out '%{http_code}' --data-binary "$sql" "$url")" || return 1
  if [[ "$status" != 200 ]]; then
    echo "Expected HTTP 200 for $user (got $status)" >&2
    cat "$tmp/query-body" >&2
    return 1
  fi
  cat "$tmp/query-body"
}
ready=0
for attempt in $(seq 1 60); do
  if [[ "$(query ntc_writer "$TEST_WRITER" 'SELECT currentUser()' 2>/dev/null)" == ntc_writer ]]; then
    ready=1
    break
  fi
  [[ "$(docker inspect -f '{{.State.Running}}' "$container")" == true ]] || break
  sleep 2
done
if [[ "$ready" != 1 ]]; then
  docker logs "$container" >&2
  echo "ClickHouse did not start or writer authentication failed" >&2
  exit 1
fi

echo "PASS: writer authenticated as ntc_writer over verified TLS"
query ntc_migrator "$TEST_MIGRATOR" 'CREATE DATABASE network_telemetry'
query ntc_migrator "$TEST_MIGRATOR" 'CREATE TABLE network_telemetry.schema_migrations (version UInt16) ENGINE=MergeTree ORDER BY version'
query ntc_migrator "$TEST_MIGRATOR" 'INSERT INTO network_telemetry.schema_migrations VALUES (1)'
[[ "$(query ntc_migrator "$TEST_MIGRATOR" 'SELECT count() FROM network_telemetry.schema_migrations')" == 1 ]]
echo "PASS: migrator created and verified the synthetic ledger row"
for table in dns_queries source_health address_bindings interface_observations link_observations network_flows; do
  query ntc_migrator "$TEST_MIGRATOR" "CREATE TABLE network_telemetry.$table (version UInt16) ENGINE=MergeTree ORDER BY version"
  [[ "$(query ntc_writer "$TEST_WRITER" "CHECK GRANT INSERT ON network_telemetry.$table")" == 1 ]]
  query ntc_writer "$TEST_WRITER" "INSERT INTO network_telemetry.$table VALUES (1)"
  [[ "$(query ntc_migrator "$TEST_MIGRATOR" "SELECT count() FROM network_telemetry.$table")" == 1 ]]
done
echo "PASS: writer can INSERT into exactly the six intended fixture tables"


# Require an authorization error, not merely an HTTP/authentication/table error.
deny() {
  local label="$1" sql="$2" status
  status="$(curl --silent --show-error --max-time 10 \
    --cacert "$tmp/tls/tls.crt" --user "ntc_writer:$TEST_WRITER" \
    --output "$tmp/denied" --write-out '%{http_code}' --data-binary "$sql" "$url")"
  if [[ ! "$status" =~ ^[45][0-9]{2}$ ]] || ! grep -Eq 'Code: 497\.|\(ACCESS_DENIED\)' "$tmp/denied"; then
    echo "Expected ACCESS_DENIED for $label (HTTP $status)" >&2
    cat "$tmp/denied" >&2
    exit 1
  fi
  echo "PASS: writer $label denied"
}
deny SELECT 'SELECT version FROM network_telemetry.schema_migrations'
deny BASE_SELECT 'SELECT version FROM network_telemetry.dns_queries'
deny BASE_DROP 'DROP TABLE network_telemetry.dns_queries'
deny BASE_TRUNCATE 'TRUNCATE TABLE network_telemetry.dns_queries'
deny BASE_ALTER 'ALTER TABLE network_telemetry.dns_queries ADD COLUMN unauthorized UInt8'
deny INSERT 'INSERT INTO network_telemetry.schema_migrations VALUES (2)'
deny CREATE 'CREATE TABLE network_telemetry.unauthorized (x UInt8) ENGINE=Memory'
deny ALTER 'ALTER TABLE network_telemetry.schema_migrations ADD COLUMN unauthorized UInt8'
deny TRUNCATE 'TRUNCATE TABLE network_telemetry.schema_migrations'
deny DROP 'DROP TABLE network_telemetry.schema_migrations'
[[ "$(query ntc_migrator "$TEST_MIGRATOR" 'SELECT count() FROM network_telemetry.schema_migrations')" == 1 ]]
echo "PASS: writer is INSERT-only; migration ledger remains unchanged"
