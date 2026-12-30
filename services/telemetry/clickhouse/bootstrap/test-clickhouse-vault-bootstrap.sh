#!/usr/bin/env bash
# Synthetic test: no cluster, no real Vault credentials.
set -euo pipefail
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export TEST_VAULT_DIR="$tmp"
cat > "$tmp/kubectl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
while [[ "$1" != vault || "$2" != token && "$2" != kv ]]; do shift; done
shift
case "$*" in
  'token lookup -format=json') echo '{}' ;;
  'kv metadata get -mount=secret services/telemetry/clickhouse/'*)
    test -f "$TEST_VAULT_DIR/${*: -1}" ;;
  'kv put -mount=secret -cas=0 services/telemetry/clickhouse/'*' -')
    target="$TEST_VAULT_DIR/${@: -2:1}"
    mkdir -p "$(dirname "$target")"
    (set -o noclobber; cat > "$target");;
  *) exit 99 ;;
esac
MOCK
chmod +x "$tmp/kubectl"
script="$(dirname "$0")/clickhouse-vault-bootstrap.sh"
PATH="$tmp:$PATH" ACTIVE=vault-0 bash "$script"
base="$tmp/services/telemetry/clickhouse"
jq -e '(.migrator|test("^[0-9a-f]{64}$")) and (.writer|test("^[0-9a-f]{64}$")) and (.reader|test("^[0-9a-f]{64}$")) and ([.migrator,.writer,.reader]|unique|length == 3)' "$base/accounts" >/dev/null
test "$(jq -r .reader "$base/accounts")" = "$(jq -r .password "$base/grafana")"
test "$(jq -r .certificate "$base/ca")" = "$(jq -r .ca "$base/grafana")"
jq -e 'keys == ["ca","password"]' "$base/grafana" >/dev/null
jq -r .certificate "$base/ca" | openssl x509 -noout -checkend 86400
before="$(sha256sum "$base/"*)"
if PATH="$tmp:$PATH" ACTIVE=vault-0 bash "$script"; then
  echo "ERROR: bootstrap unexpectedly accepted existing path" >&2; exit 1
fi
test "$before" = "$(sha256sum "$base/"*)"
echo 'PASS: synthetic Vault bootstrap, separate CA/reader/account contracts and overwrite protection'
