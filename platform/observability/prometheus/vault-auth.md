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
policies to the generator ServiceAccount. The previously tested direct Kubernetes auth role can be removed after ESO
verification (see cleanup below).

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

## Legacy token cleanup

The static token has been retired from Terraform, the seed script and the
Semaphore ExternalSecret and forwarded environment. The Prometheus
`vault-prometheus-token` ExternalSecret and its target Secret are still
required by the generator; do not delete either.

1. Confirm Prometheus scrapes succeed beyond the generated token's one-hour
   TTL and that ESO refreshes successfully. Merge the cleanup and let Flux
   reconcile Semaphore. Ensure no Terraform task is running before restarting it.
2. Verify the live Semaphore ExternalSecret no longer refers to the old key:

   ```bash
   kubectl -n semaphoreui get externalsecret semaphoreui-terraform-env -o json | \
     jq -e 'all(.spec.data[]?; .secretKey != "TF_VAR_vault_prometheus_metrics_token")'
   ```

3. In an authenticated Vault admin session, remove only the obsolete fields
   with JSON merge patch. Terraform intentionally ignores updates to existing
   KV data, so a Terraform apply alone does not remove these fields. Preserve
   all other keys, including Vault OIDC credentials and Terraform inputs.
   If CAS is required, include the current version in `options.cas` for each patch.

   ```bash
   vault patch secret/data/infra/vault - <<'JSON'
   {"data":{"prometheus-metrics-token":null}}
   JSON

   vault patch secret/data/infra/terraform - <<'JSON'
   {"data":{"vault_prometheus_metrics_token":null}}
   JSON
   ```

   The old token was already invalid. Do not revoke generated tokens or destroy
   the shared KV records/versions to remove one property. Older KV versions,
   Terraform state history, backups and local tfvars may retain the invalid
   credential; remove the obsolete local tfvars/environment entries and handle
   retained history according to the existing retention policy.

4. Semaphore's ExternalSecret uses `creationPolicy: Merge`, so explicitly
   remove its stale Secret key if present. Then refresh and restart using the
   existing gated helper (run from the repository root):

   ```bash
   kubectl -n semaphoreui patch secret semaphoreui-terraform-env \
     --type=merge -p '{"data":{"TF_VAR_vault_prometheus_metrics_token":null}}'
   ./automation/infra-as-code/terraform/bootstrap/refresh-semaphore-env.sh
   ```

   Verify the retired key remains absent and Semaphore Terraform plans still work.
   Do not use a whole-record Vault write or a whole-Secret replacement.

5. Remove the unused direct Kubernetes login role created for the initial
   authentication test:

   ```bash
   vault delete auth/kubernetes/role/prometheus-metrics
   ```

   Keep `auth/kubernetes/role/prometheus-metrics-generator`,
   `auth/token/roles/prometheus-metrics`, and both metrics policies. Deleting
   the direct role prevents new direct logins; previously issued tokens expire
   according to their TTL. Recheck `up{job="vault"}` after cleanup.

## Security

The generated credential is stored in a Kubernetes Secret (etcd); enforce
Secret RBAC and encryption at rest. Existing internal Vault HTTP is unchanged;
TLS remains a separate hardening task. Generated tokens are not revoked by ESO
cleanup in this version, so use the bounded TTL and dedicated policy.

References: [VaultDynamicSecret](https://external-secrets.io/latest/api/generator/vault/),
[Vault token roles](https://developer.hashicorp.com/vault/api-docs/auth/token).
