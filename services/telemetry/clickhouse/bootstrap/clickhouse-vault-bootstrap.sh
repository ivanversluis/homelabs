#!/usr/bin/env bash
# Run only against the reviewed target context after logging in to the active Vault pod.
# No secrets in command arguments, output, or Git. CAS=0 refuses to overwrite a path.
set -euo pipefail
set +x
umask 077
ACTIVE="${ACTIVE:-vault-0}"
case "$ACTIVE" in vault-0|vault-1|vault-2) ;; *) echo "Invalid active Vault pod" >&2; exit 1 ;; esac
for cmd in kubectl openssl jq; do command -v "$cmd" >/dev/null; done
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
base=services/telemetry/clickhouse
vault_exec() { kubectl -n vault exec -i "$ACTIVE" -c vault -- vault "$@"; }
# Verify authentication and KV mount access before generating values.
vault_exec token lookup -format=json >/dev/null
# CAS provides the authoritative non-overwrite guarantee.
for path in accounts ca grafana; do
  if vault_exec kv metadata get -mount=secret "$base/$path" >/dev/null 2>&1; then
    echo "Existing path $base/$path; stop and review the coordinated secret set." >&2
    exit 1
  fi
done
# Store the CA private key only in the CA path; cert-manager manages leaf rotation.
openssl req -x509 -newkey rsa:3072 -nodes -days 730 -sha256 \
  -subj '/CN=NTC ClickHouse internal CA' \
  -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -keyout "$tmp/ca.key" -out "$tmp/ca.crt" 2>/dev/null
for role in migrator writer reader; do openssl rand -hex 32 | tr -d '\n' >"$tmp/$role"; done
jq -n --rawfile migrator "$tmp/migrator" --rawfile writer "$tmp/writer" --rawfile reader "$tmp/reader" \
  '{migrator:$migrator,writer:$writer,reader:$reader}' |
  vault_exec kv put -mount=secret -cas=0 "$base/accounts" - >/dev/null
jq -n --rawfile certificate "$tmp/ca.crt" --rawfile key "$tmp/ca.key" \
  '{certificate:$certificate,key:$key}' |
  vault_exec kv put -mount=secret -cas=0 "$base/ca" - >/dev/null
jq -n --rawfile password "$tmp/reader" --rawfile ca "$tmp/ca.crt" \
  '{password:$password,ca:$ca}' |
  vault_exec kv put -mount=secret -cas=0 "$base/grafana" - >/dev/null
echo 'Created three ClickHouse KV entries. No secret values printed.'
