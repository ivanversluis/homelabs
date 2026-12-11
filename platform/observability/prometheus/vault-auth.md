# Prometheus: Vault workload authentication

Prometheus uses its existing Kubernetes ServiceAccount (`observability/prometheus`)
to authenticate to Vault instead of a manually managed bearer token. Vault Agent
exchanges a projected JWT (audience `vault`) for a renewable Vault service token.
The Agent writes it to a memory-backed volume; Prometheus reads it on each scrape.
No new Kubernetes RBAC grants or NetworkPolicy rules are required.

## Vault permissions (administrator prerequisite)

The following configuration reproduces the validated ServiceAccount login and
metrics access. Run from an authenticated Vault administrator session; do not
reconfigure the shared Kubernetes auth mount.

```bash
vault policy write prometheus-metrics - <<'EOF'
path "sys/metrics" {
  capabilities = ["read", "list"]
}
EOF

vault write auth/kubernetes/role/prometheus-metrics \
  bound_service_account_names=prometheus \
  bound_service_account_namespaces=observability \
  audience=vault \
  token_policies=prometheus-metrics \
  token_ttl=1h \
  token_max_ttl=24h
```

The role is restricted to that namespace and ServiceAccount. The custom policy
grants only the metrics path; retain the normal default policy for token
self-renewal. Kubernetes rotates the projected JWT. The Agent renews its Vault
token and reauthenticates when renewal is no longer possible.

## Rollout and verification

After Flux reconciles, the existing Recreate Deployment rolls once; expect a
short scrape gap. The Agent retries authentication without blocking Prometheus
startup. Run the following checks without displaying any token:

```bash
kubectl -n observability rollout status deployment/prometheus
kubectl -n observability logs deployment/prometheus -c vault-agent --tail=50
kubectl -n observability exec deployment/prometheus -c prometheus -- \
  sh -c 'test -s /run/vault-token/token'
kubectl -n observability port-forward svc/prometheus 9090:9090
```

In a separate terminal:

```bash
curl -fsS http://localhost:9090/api/v1/targets | \
  jq '.data.activeTargets[] | select(.labels.job == "vault") | {health,lastError}'
```

Expected: `health` is `up`, `lastError` is empty, and `up{job="vault"}` is 1.
Confirm other scrape jobs remain healthy and repeat after token renewal and
reauthentication beyond the 24-hour maximum TTL.

## Follow-up

Keep the legacy ExternalSecret and Terraform secret property until live
verification succeeds. They are no longer mounted by Prometheus. Remove them
in a separate reviewed cleanup; never delete the shared Vault KV record.
Reverting manifests alone does not restore an invalid legacy token.
Internal Vault HTTP remains unchanged; TLS is a separate hardening task.

References: [Kubernetes auto-auth](https://developer.hashicorp.com/vault/docs/agent-and-proxy/autoauth/methods/kubernetes),
[file sink](https://developer.hashicorp.com/vault/docs/agent-and-proxy/autoauth/sinks/file).
