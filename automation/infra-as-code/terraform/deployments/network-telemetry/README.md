# Network Telemetry ESO policies

Run the existing Semaphore Terraform plan/apply against the shared deployment
state. The import block adopts the already-created ClickHouse policy. Review
that the plan preserves its exact three read paths, creates only the separate
NTC policy, and does not change any unrelated resources. No secret values
are managed or read by Terraform.

The existing Kubernetes-auth role `external-secrets` is managed separately by
Vault platform administrators. The Terraform runner intentionally cannot
modify authentication roles; do not broaden its permissions or replace the
role's existing list of bindings. The ClickHouse policy should already be
attached. After applying, attach the new NTC ACL policy alongside it using an
authorized Vault operator session:

```bash
# Run in the authenticated Vault CLI environment (requires jq).
role=auth/kubernetes/role/external-secrets
vault read -format=json "$role" | jq -r '.data.token_policies[]'
POLICIES=$(vault read -format=json "$role" | jq -er '
  .data.token_policies + ["eso-read-services-clickhouse","eso-read-services-telemetry-ntc"]
  | unique | join(",")')
# Review the complete list before proceeding; coordinate with other role admins.
printf '%s\n' "$POLICIES"
vault write "$role" token_policies="$POLICIES"
vault read -format=json "$role" | jq '.data | {token_policies,bound_service_account_names,bound_service_account_namespaces,token_ttl}'
unset POLICIES
```

Vault Kubernetes auth supports updating selected role fields; only the token
policy list is updated here. Verify the service account bindings, TTL and
existing policies are unchanged. Existing ESO tokens may need to expire or the
ESO controller may need a controlled restart before the new policy is used.
Scope is read-only exact KV v2 data paths; no metadata listing, secrets
creation, registry PAT retrieval by Terraform, or role management permissions.
