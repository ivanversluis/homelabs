#!/usr/bin/env bash
# Run from the trusted operator workstation, never from CI or a Vault-backed job.
set -euo pipefail
umask 077
: "${CTX:?Set CTX to the independently verified Kubernetes context}"
ACTIVE="${ACTIVE:-vault-0}"
case "$ACTIVE" in vault-0|vault-1|vault-2) ;; *) exit 1 ;; esac
BASE="$(cd "$(dirname "$0")" && pwd)"
v() { kubectl --context "$CTX" -n vault exec "$ACTIVE" -c vault -- vault "$@"; }
vi() { kubectl --context "$CTX" -n vault exec -i "$ACTIVE" -c vault -- vault "$@"; }
fail() { echo "STOP: $*" >&2; exit 1; }

# No credentials on argv, shell trace or disk. Existing CLI token helper must
# already hold an authorized production operator token.
v status -format=json | jq -e '.initialized and (.sealed == false) and .ha_enabled and .is_self == true and .storage_type == "raft"' >/dev/null
v token lookup -format=json | jq -e '.data.policies | index("root") != null' >/dev/null
ACCESSOR=$(v auth list -format=json | jq -er '."oidc/" | select(.type == "oidc") | .accessor')
DOMAIN=$(kubectl --context "$CTX" -n flux-system get secret flux-domain-vars -o jsonpath='{.data.DOMAIN}' | base64 -d)
[[ "$DOMAIN" =~ ^[A-Za-z0-9][A-Za-z0-9.-]+$ ]] || fail "Invalid domain substitution"
ISSUER="https://auth.$DOMAIN/application/o/vault/"
CALLBACK="https://vault.$DOMAIN/ui/vault/auth/oidc/oidc/callback"
CLI_CALLBACK="http://localhost:8250/oidc/callback"
CLIENT=$(v kv get -field=OAUTH_CLIENT_ID secret/infra/vault)
test -n "$CLIENT"
v secrets list -format=json | jq -e '."secret/" | .type=="kv" and .options.version=="2"' >/dev/null
WORK=$(mktemp -d "$HOME/vault-oidc-review.XXXXXXXX")
v read -format=json auth/oidc/config > "$WORK/config-before.json"
v list -format=json auth/oidc/role > "$WORK/roles-before.json"
for role in $(jq -er '.[]' "$WORK/roles-before.json"); do
  [[ "$role" =~ ^[A-Za-z0-9_-]+$ ]] || fail "Review unusual role name manually"
  v read -format=json "auth/oidc/role/$role" > "$WORK/role-$role.json"
done
v auth list -format=json > "$WORK/auth-before.json"
printf 'Private rollback metadata: %s\n' "$WORK"
echo "Confirm the current Authentik provider, client ID and credentials in the existing KV,"
echo "group bindings and profile mapping, verified independent backup, and reviewed existing Vault roles."
read -r -p 'Type APPLY to configure the approved role and groups: ' approval
test "$approval" = APPLY || fail "Not approved"

# Return 3 ONLY for a confirmed empty/not-found result; any API error stops.
optional() {
  local result rc=0 err
  err=$(mktemp "$WORK/error.XXXXXX")
  result=$(v "$@" 2>"$err") || rc=$?
  if [ "$rc" = 0 ]; then rm -f "$err"; printf '%s\n' "$result"; return 0; fi
  if [ "$rc" = 2 ] && { grep -q '^No value found at ' "$err" || grep -q '^No value found at ' <<< "$result"; }; then rm -f "$err"; return 3; fi
  # An empty JSON alias list can exit 2 without a not-found message.
  # Confirm the empty result using table output; never accept an API error.
  if [ "$rc" = 2 ] && [ "$*" = "list -format=json identity/group-alias/id" ]; then
    local table table_rc=0
    table=$(v list -format=table identity/group-alias/id 2>&1) || table_rc=$?
    if [ "$table_rc" = 2 ] &&
       grep -Eq '^No value found at identity/group-alias/id/?$|^No entries found\.?$' <<< "$table" &&
       ! grep -Eq 'Code: [45][0-9][0-9]|Error (listing|making|reading)' <<< "$table"; then
      rm -f "$err"
      return 3
    fi
    printf '%s\n' "$table" >&2
  fi
  cat "$err" >&2; rm -f "$err"; return 1
}

# Vault policy read returns a distinct 'No policy named' error for absent policy,
# so use the authoritative list before writing and compare existing policies.
POLICIES=$(v policy list -format=json)
for kind in admin reader; do
  name="homelab-oidc-$kind"
  if jq -e --arg p "$name" 'index($p) != null' <<< "$POLICIES" >/dev/null; then
    existing=$(v policy read "$name")
    [ "$existing" = "$(cat "$BASE/$kind.hcl")" ] || fail "Existing policy $name differs"
  else
    vi policy write "$name" - < "$BASE/$kind.hcl"
  fi
done

ensure_group() {
  local name=$1 policy=$2 claim=$3 data rc gid aliases alias_id alias_data
  if data=$(optional read -format=json "identity/group/name/$name"); then
    jq -e --arg p "$policy" '.data.type=="external" and (.data.policies|sort)==[$p]' <<< "$data" >/dev/null || fail "Existing group $name differs"
  else
    rc=$?
    [ "$rc" = 3 ] || fail "Cannot inspect group $name"
    v write identity/group name="$name" type=external policies="$policy" >/dev/null
    data=$(v read -format=json "identity/group/name/$name")
  fi
  gid=$(jq -er '.data.id' <<< "$data")
  # Never take over an existing alias, even if the group name looks familiar.
  if aliases=$(optional list -format=json identity/group-alias/id); then
    while IFS= read -r alias_id; do
      alias_data=$(v read -format=json "identity/group-alias/id/$alias_id")
      if jq -e --arg a "$ACCESSOR" --arg n "$claim" '.data.mount_accessor==$a and .data.name==$n' <<< "$alias_data" >/dev/null; then
        jq -e --arg g "$gid" '.data.canonical_id==$g' <<< "$alias_data" >/dev/null || fail "Alias $claim belongs to a different group"
        return
      fi
    done < <(jq -er '.[]' <<< "$aliases")
  else
    rc=$?
    [ "$rc" = 3 ] || fail "Cannot list group aliases"
  fi
  jq -e '(.data.alias.id // "") == ""' <<< "$data" >/dev/null || fail "Group $name already has a different alias"
  v write identity/group-alias name="$claim" mount_accessor="$ACCESSOR" canonical_id="$gid" >/dev/null
}
ensure_group homelab-oidc-admins homelab-oidc-admin "Vault Admins"
ensure_group homelab-oidc-readers homelab-oidc-reader "Vault Readers"

# Explicit claim list is OR matching; neither role selection nor token policies
# grants Admin. Identity group aliases supply the authorized permissions.
jq -n --arg ui "$CALLBACK" --arg cli "$CLI_CALLBACK" --arg aud "$CLIENT" \
  '{role_type:"oidc",user_claim:"sub",groups_claim:"groups",
    oidc_scopes:["profile","email"],bound_audiences:[$aud],
    allowed_redirect_uris:[$ui,$cli],bound_claims_type:"string",
    bound_claims:{groups:["Vault Admins","Vault Readers"]},
    token_policies:[],token_ttl:"1h",token_max_ttl:"4h",
    token_explicit_max_ttl:"4h",verbose_oidc_logging:false}' > "$WORK/role-desired.json"
# Refuse to replace an unknown, preexisting homelab role. Operator must review it.
if jq -e 'index("homelab") != null' "$WORK/roles-before.json" >/dev/null; then
  read -r -p 'Reviewed existing homelab role; type REPLACE to reconcile it: ' approval
  test "$approval" = REPLACE || fail "Existing role not approved"
fi
vi write auth/oidc/role/homelab - < "$WORK/role-desired.json"
# Read client ID and secret directly from existing KV and stream JSON over stdin.
# Never write the secret or JWT to the workstation filesystem.
v kv get -format=json secret/infra/vault |
  jq -e --arg issuer "$ISSUER" --arg client "$CLIENT" '
    .data.data | select(.OAUTH_CLIENT_ID==$client and (.OAUTH_CLIENT_SECRET|type=="string" and length>0)) |
    {oidc_discovery_url:$issuer,oidc_client_id:.OAUTH_CLIENT_ID,
     oidc_client_secret:.OAUTH_CLIENT_SECRET,bound_issuer:$issuer,default_role:"homelab"}' |
  vi write auth/oidc/config - >/dev/null
# Generate a transient auth URL to verify the configured callback without emitting it.
v write -format=json auth/oidc/oidc/auth_url role=homelab redirect_uri="$CALLBACK" |
  jq -e '(.data.auth_url // "") | length > 0' >/dev/null
echo "OIDC authorization URL generated. Test named Admin, Reader and unassigned users."
echo "Do not remove legacy roles or revoke root until their use and rollback are reviewed."
