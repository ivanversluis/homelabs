#!/usr/bin/env bash
# Explicit operator action only; no Flux/CI invocation or automatic grant.
set -euo pipefail
umask 077
mode="${1:---probe}"
case "$mode" in --probe|--enable) ;; *) echo "Usage: $0 [--probe|--enable]" >&2; exit 1 ;; esac
[ "$#" -le 1 ] || exit 1
: "${CTX:?Set CTX to the independently verified Kubernetes context}"
ACTIVE="${ACTIVE:-vault-0}"
case "$ACTIVE" in vault-0|vault-1|vault-2) ;; *) exit 1 ;; esac
BASE="$(cd "$(dirname "$0")" && pwd)"
v() { kubectl --context "$CTX" -n vault exec "$ACTIVE" -c vault -- vault "$@"; }
vi() { kubectl --context "$CTX" -n vault exec -i "$ACTIVE" -c vault -- vault "$@"; }
fail() { echo "STOP: $*" >&2; exit 1; }

v status -format=json | jq -e '.initialized and (.sealed == false) and .ha_enabled and .is_self == true and .storage_type == "raft"' >/dev/null
v token lookup -format=json | jq -e '.data.policies | index("root") != null' >/dev/null
config=$(v read -format=json auth/oidc/config)
jq -e '.data.default_role=="homelab"' <<< "$config" >/dev/null || fail "Unexpected default role"
client=$(jq -er '.data.oidc_client_id | select(type=="string" and length>0)' <<< "$config")
base_role=$(v read -format=json auth/oidc/role/homelab)
jq -e --arg c "$client" '.data | .role_type=="oidc" and .user_claim=="sub" and .groups_claim=="groups" and (.bound_audiences|index($c)!=null) and (.bound_claims.groups|index("Vault Admins")!=null)' <<< "$base_role" >/dev/null
domain=$(kubectl --context "$CTX" -n flux-system get secret flux-domain-vars -o jsonpath='{.data.DOMAIN}' | base64 -d)
[[ "$domain" =~ ^[A-Za-z0-9][A-Za-z0-9.-]+$ ]] || fail "Invalid domain substitution"
callback="https://vault.$domain/ui/vault/auth/oidc/oidc/callback"
cli_callback="http://localhost:8250/oidc/callback"
jq -e --arg ui "$callback" --arg cli "$cli_callback" '(.data.allowed_redirect_uris|sort)==([$ui,$cli]|sort)' <<< "$base_role" >/dev/null || fail "Unexpected redirect URIs"
role=platform-operator-probe
policy=homelab-oidc-operator
token_policies='[]'
ttl=300
if [ "$mode" = --enable ]; then
  role=platform-operator
  token_policies='["homelab-oidc-operator"]'
  ttl=900
fi
roles=$(v list -format=json auth/oidc/role)
jq -e --arg role "$role" 'type=="array" and index($role)==null' <<< "$roles" >/dev/null || fail "Role already exists; review manually"
if [ "$mode" = --probe ]; then
  jq -e 'index("platform-operator")==null' <<< "$roles" >/dev/null || fail "Operator role already exists; review and contain existing access before probing"
fi
validate_role() {
  local name="$1" expected_policies="$2" seconds="$3"
  v read -format=json "auth/oidc/role/$name" | jq -e \
    --argjson p "$expected_policies" --argjson ttl "$seconds" \
    --arg aud "$client" --arg ui "$callback" --arg cli "$cli_callback" '
    .data | .role_type=="oidc" and .user_claim=="sub" and .groups_claim=="groups" and
    (.oidc_scopes|sort)==(["profile","email","entitlements"]|sort) and
    .bound_audiences==[$aud] and
    (.allowed_redirect_uris|sort)==([$ui,$cli]|sort) and
    (.token_policies // [])==$p and .token_explicit_max_ttl==$ttl and
    .token_max_ttl==$ttl and .token_ttl==$ttl and .token_period==0 and
    .token_type=="service" and .max_age==60 and .verbose_oidc_logging==false and
    .bound_claims_type=="string" and
    .bound_claims=={groups:["Vault Admins"],entitlements:["Vault Platform Operator"]}' >/dev/null
}
if [ "$mode" = --enable ]; then
  validate_role platform-operator-probe '[]' 300 || fail "Verified probe role required"
  policies=$(v policy list -format=json)
  jq -e 'type=="array"' <<< "$policies" >/dev/null
  if jq -e --arg p "$policy" 'index($p)!=null' <<< "$policies" >/dev/null; then
    [ "$(v policy read "$policy")" = "$(cat "$BASE/operator.hcl")" ] || fail "Existing operator policy differs"
  fi
  echo "Review operator.hcl; this is snapshot and read-only operational inspection, not root."
  echo "Confirm live probe tests: no-grant denial, named-grant success with MFA,"
  echo "fresh-login denial after expiry and after explicit grant removal, Reader denial,"
  echo "and normal role unchanged. Do not rely on expiry unless proved on this version."
  echo "Confirm no active grant, independent recovery/backups, and no existing elevated identity attachments."
  read -r -p 'Type ENABLE-OPERATOR after successful tests: ' approval
  test "$approval" = ENABLE-OPERATOR || fail "Not approved"
  if ! jq -e --arg p "$policy" 'index($p)!=null' <<< "$policies" >/dev/null; then
    vi policy write "$policy" - < "$BASE/operator.hcl"
  fi
else
  echo "The probe issues only normal baseline/identity permissions, never the operator policy."
  echo "Confirm entitlement and scope exist, no active grants, and independent recovery is available."
  read -r -p 'Type APPLY-PROBE to validate claim gates: ' approval
  test "$approval" = APPLY-PROBE || fail "Not approved"
fi
jq -n --arg ui "$callback" --arg cli "$cli_callback" --arg aud "$client" --argjson p "$token_policies" --arg ttl "${ttl}s" \
  '{role_type:"oidc",user_claim:"sub",groups_claim:"groups",
    oidc_scopes:["profile","email","entitlements"],bound_audiences:[$aud],
    allowed_redirect_uris:[$ui,$cli],bound_claims_type:"string",
    bound_claims:{groups:["Vault Admins"],entitlements:["Vault Platform Operator"]},
    token_policies:$p,token_type:"service",token_ttl:$ttl,
    token_max_ttl:$ttl,token_explicit_max_ttl:$ttl,token_period:0,
    max_age:60,verbose_oidc_logging:false}' |
  vi write "auth/oidc/role/$role" -
validate_role "$role" "$token_policies" "$ttl" || fail "Created role does not match expected configuration; review immediately"
v read -format=json auth/oidc/config | jq -e '.data.default_role=="homelab"' >/dev/null
echo "Role created without changing normal OIDC configuration. No entitlement was granted."
if [ "$mode" = --probe ]; then
  echo "Test denial, approved login, expiry and explicit removal before enabling operator access."
else
  echo "Test effective operator capabilities; remove the grant at the end and revoke test tokens."
fi
