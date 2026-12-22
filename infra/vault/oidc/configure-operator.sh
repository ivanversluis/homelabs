#!/usr/bin/env bash
# Explicit operator action only; no Flux/CI invocation or automatic grant.
set -euo pipefail
umask 077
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
role=platform-operator
policy=homelab-oidc-operator
roles=$(v list -format=json auth/oidc/role)
jq -e --arg role "$role" 'type=="array" and index($role)==null' <<< "$roles" >/dev/null || fail "Role already exists; review manually"
policies=$(v policy list -format=json)
jq -e 'type=="array"' <<< "$policies" >/dev/null
if jq -e --arg p "$policy" 'index($p)!=null' <<< "$policies" >/dev/null; then
  [ "$(v policy read "$policy")" = "$(cat "$BASE/operator.hcl")" ] || fail "Existing operator policy differs"
fi

echo "Review operator.hcl; this is snapshot and read-only operational inspection, not root."
echo "Confirm the Authentik entitlement exists without standing grants, the entitlements"
echo "scope mapping is assigned, MFA and expired-grant denial are ready for testing,"
echo "and independent root recovery and backups are available."
read -r -p 'Type APPLY-OPERATOR to create the opt-in role: ' approval
test "$approval" = APPLY-OPERATOR || fail "Not approved"
if ! jq -e --arg p "$policy" 'index($p)!=null' <<< "$policies" >/dev/null; then
  vi policy write "$policy" - < "$BASE/operator.hcl"
fi
jq -n --arg ui "$callback" --arg cli "$cli_callback" --arg aud "$client" --arg p "$policy" \
  '{role_type:"oidc",user_claim:"sub",groups_claim:"groups",
    oidc_scopes:["profile","email","entitlements"],bound_audiences:[$aud],
    allowed_redirect_uris:[$ui,$cli],bound_claims_type:"string",
    bound_claims:{groups:["Vault Admins"],entitlements:["Vault Platform Operator"]},
    token_policies:[$p],token_type:"service",token_ttl:"15m",
    token_max_ttl:"15m",token_explicit_max_ttl:"15m",token_period:0,
    max_age:60,verbose_oidc_logging:false}' |
  vi write "auth/oidc/role/$role" -
v read -format=json "auth/oidc/role/$role" | jq -e --arg p "$policy" '
  .data | .token_policies==[$p] and .token_explicit_max_ttl==900 and
  .token_max_ttl==900 and .token_ttl==900 and .token_period==0 and
  .bound_claims=={groups:["Vault Admins"],entitlements:["Vault Platform Operator"]}' >/dev/null
v read -format=json auth/oidc/config | jq -e '.data.default_role=="homelab"' >/dev/null
echo "Role created without changing normal OIDC configuration. No entitlement was granted."
echo "Test denial before approval, allowed capabilities during approval, and expiry before production use."
