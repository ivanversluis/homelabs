# Prometheus: Vault tokens via External Secrets Operator

Prometheus uses its existing ServiceAccount and mounted Kubernetes Secret. ESO
requests a short-lived JWT for a separate ServiceAccount, authenticates to
Vault and creates a metrics-only token through a restricted token role.
ESO replaces the token every 15 minutes; the token expires after one hour.
Only the generated token is stored in the existing Secret. No sidecar,
long-lived ServiceAccount token Secret, new network policy or workload RBAC
grant is required.

## Vault administrator setup

From an authenticated Vault admin session, configure the following. The
shared Kubernetes auth mount is already configured and must not be changed.

```bash
vault policy write prometheus-metrics - <<'EOF'
path "sys/metrics" {
  capabilities = ["read", "list"]
}
EOF

vault write auth/token/roles/prometheus-metrics \
  allowed_policies=prometheus-metrics \
  orphan=true \
  renewable=false \
  token_type=service \
  token_no_default_policy=true \
  token_explicit_max_ttl=1h

vault policy write prometheus-metrics-generator - <<'EOF'
path "auth/token/create/prometheus-metrics" {
  capabilities = ["update"]
}
EOF

vault write auth/kubernetes/role/prometheus-metrics-generator \
  bound_service_account_names=prometheus-vault-generator \
  bound_service_account_namespaces=observability \
  audience=vault \
  token_policies=prometheus-metrics-generator \
  token_ttl=10m \
  token_max_ttl=10m
```

The Kubernetes role grants token generation, not metrics or general Vault
administration. The token-creation role permits only the metrics policy and
caps the lifetime. The orphan token is not revoked when the generator's
login token expires or is revoked. Do not assign extra Vault identity
policies to the generator ServiceAccount. The previously tested direct
Kubernetes auth role `auth/kubernetes/role/prometheus-metrics` can be removed
after ESO verification; do not delete the `prometheus-metrics` policy or the
separately named token role under `auth/token/roles/`.

## Reconciliation and verification

ESO v2.13.0's VaultDynamicSecret generator supports `resultType: Auth`.
It requests a JWT through Kubernetes TokenRequest. The chart enables
`serviceaccounts/token` creation by default. The existing ESO controller
and Vault network policies already support this flow.
The ExternalSecret admission validator checks the generator reference
structure, not whether the referenced object already exists; reconciliation
can retry until the ServiceAccount and generator are available.

After the Vault setup, merge and reconcile the existing observability
Kustomization. The ExternalSecret and its target name remain unchanged,
so there is no ownership transfer or Prometheus Deployment rollout.

```bash
kubectl -n observability wait --for=condition=Ready \
  externalsecret/vault-prometheus-token --timeout=120s
kubectl -n observability get externalsecret vault-prometheus-token \
  -o jsonpath='{.status.refreshTime}{"\n"}'
kubectl -n observability port-forward svc/prometheus 9090:9090
```

In a second terminal:

```bash
curl -fsS http://localhost:9090/api/v1/targets | \
  jq '.data.activeTargets[] | select(.labels.job == "vault") | {health,lastError}'
```

Expect `up` and an empty error. Check that ESO refreshTime advances and the
Secret resourceVersion changes after 15 minutes without displaying its
contents; confirm `up{job="vault"}` remains 1 beyond one hour. Kubernetes
updates mounted Secret directories asynchronously, and Prometheus reads
the bearer-token file on each request. No restart is normally required.
Alert on unsuccessful refresh and scrape failures. A prolonged ESO/Vault
outage can prevent rotation; the current token expires after at most one hour.

## Cleanup and security

Once rotation is verified, remove the obsolete static token input/property
from Terraform in a separate reviewed change. Do not delete the shared KV
record. The old credential is not used by the new ExternalSecret. Reverting
to the old source does not restore an invalid static token. The generated
credential is stored in a Kubernetes Secret (etcd); enforce Secret RBAC and
encryption at rest. Existing internal Vault HTTP is unchanged; TLS remains
a separate hardening task. Generated tokens are not revoked by ESO cleanup
in this version, so use the bounded TTL and dedicated policy.

References: [VaultDynamicSecret](https://external-secrets.io/latest/api/generator/vault/),
[Vault token roles](https://developer.hashicorp.com/vault/api-docs/auth/token).
