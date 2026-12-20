# Homelable — internal infrastructure inventory

## Scope and ownership

- [Upstream v3.8.0](https://github.com/Pouzor/homelable/releases/tag/v3.8.0); official [backend](https://github.com/Pouzor/homelable/pkgs/container/homelable-backend) and [frontend](https://github.com/Pouzor/homelable/pkgs/container/homelable-frontend) images are pinned to their multi-arch release digests.
- Dedicated Flux owner: homelable (infra), not the root infra aggregator.
- Kong HTTPS ingress: homelable.<domain>. No public DNS/Tunnel/Access creation, no MCP, no live/docs sharing, no Git sync. GitHub remains the desired-state source of truth.
- SQLite and uploaded media: /app/data on a 2Gi longhorn-worker RWO PVC. One backend replica with Recreate avoids concurrent access. Namespace and PVC are protected from Flux prune; Retain storage adds recovery protection.
- Native OIDC only. All admitted identities can modify inventory; restrict the Authentik application to the Homelable Admins group. A group binding is enforced in Authentik, not application-level RBAC. Existing app sessions expire after 60 minutes; removing a user from the group does not immediately revoke an active session.
- Gatus owns service health monitoring; Homelable periodic status checks are disabled. Homepage displays mapped node and pending-device counts through the key-protected stats endpoint. Browser links are LAN-only.
- No Kubernetes API access, host networking, raw socket capability, or privileged containers. Non-root ping uses a pod-local ping group range; Nmap uses unprivileged TCP connect scans. Initial ranges and network policy allow only the two documented device LANs (192.168.21.0/24 and 192.168.201.0/24). Management/cluster VLAN scanning, internet access and L2 MAC discovery are intentionally not enabled. Hosts that suppress ping may not be discovered; validate from the pod. No scans are triggered by deployment.
- The frontend uses an explicit non-root nginx config preserving the upstream HTTP API and WebSocket paths. The API schema is not exposed through ingress. The application stores sensitive topology; do not enable key-based public sharing. Access to any app media endpoints should be tested before expanding the audience.

## 1. Provision OIDC via SemaphoreUI Terraform

Review a plan from the approved branch (or main after merge) against the existing single Terraform state; only the new Homelable module should change. Use the existing Terraform environment/provider credentials. The below is an intentionally targeted onboarding plan, not a full drift apply:

```bash
cd automation/infra-as-code/terraform/deployments
terraform init -input=false
terraform plan -target=module.homelable -out=homelable.tfplan
# Review the plan before applying (do not commit the sensitive plan file).
terraform apply homelable.tfplan
rm -f homelable.tfplan
```

This reuses the Authentik OIDC and Vault secret modules via an internal-only composition, creates the confidential provider and group binding, and stores the OIDC credentials at secret/infra/homelable. It does not create Cloudflare resources. In Authentik, add your account to Homelable Admins and verify that an unassigned account is denied. The application slug is homelable and redirect URI is https://homelable.<domain>/api/v1/auth/oidc/callback.

Do not pre-seed the OIDC path before Terraform; the resource module creates the initial secret. Runtime-only credentials are kept at a separate path so future changes to the OIDC secret cannot overwrite them.

## 2. Create runtime keys in Vault

Use your existing authenticated Vault CLI session in the active Vault pod (vault-0 for the declared single-node deployment; check live state if HA was introduced). Do not use an unsealed root token in scripts or paste credentials into chat/Git. The following creates two independent 256-bit secrets, only if the path does not already exist. CAS=0 refuses to overwrite an existing secret.

```bash
kubectl -n vault exec -it vault-0 -- sh
# Inside the Vault pod; authenticate with an authorized operator token if needed.
set -eu
vault token lookup >/dev/null
vault kv get -mount=secret -field=OAUTH_CLIENT_ID infra/homelable >/dev/null

# Do not run with shell tracing enabled. No key is printed or placed on argv.
SECRET_KEY="$(od -An -v -tx1 -N32 /dev/urandom | tr -d ' \n')"
HOMEPAGE_API_KEY="$(od -An -v -tx1 -N32 /dev/urandom | tr -d ' \n')"
test "${#SECRET_KEY}" -eq 64
test "${#HOMEPAGE_API_KEY}" -eq 64
printf '{"SECRET_KEY":"%s","HOMEPAGE_API_KEY":"%s"}' "$SECRET_KEY" "$HOMEPAGE_API_KEY" |
  vault kv put -mount=secret -cas=0 infra/homelable-runtime -
unset SECRET_KEY HOMEPAGE_API_KEY
exit
```

If Vault reports a CAS mismatch, the path already exists; verify the two property names without printing values. Never rotate working session or widget keys unintentionally. Rotation requires restarting both consuming deployments after ESO sync, and rotating SECRET_KEY invalidates existing Homelable sessions.

The existing ClusterSecretStore vault-backend uses auth/kubernetes/role/external-secrets and the external-secrets-operator service account. If it still has the repository's broad read-only policy external-secrets-operator, ESO can already read both paths. Terraform also creates these narrower policies:

- eso-read-infra-homelable
- eso-read-infra-homelable-runtime

If ESO reports permission denied and the live role is restricted to per-app policies, add the two policies without discarding existing policies or changing the service-account binding. Run on a kubectl client with jq, after confirming the role and both policies exist. This is additive, not a role re-bootstrap; coordinate if someone else is changing the Vault role.

```bash
kubectl -n vault exec vault-0 -- vault policy read eso-read-infra-homelable
kubectl -n vault exec vault-0 -- vault policy read eso-read-infra-homelable-runtime
kubectl -n vault exec vault-0 -- vault read -format=json auth/kubernetes/role/external-secrets |
  jq '.data | {bound_service_account_names,bound_service_account_namespaces,token_policies,policies}'

# Preserve all existing policy names and the namespace selector on update.
set -o pipefail
kubectl -n vault exec vault-0 -- vault read -format=json auth/kubernetes/role/external-secrets |
  jq -e '.data | select(.bound_service_account_names | index("external-secrets-operator")) |
    {token_policies: (((.token_policies // []) + (.policies // []) +
      ["eso-read-infra-homelable","eso-read-infra-homelable-runtime"]) | unique),
     bound_service_account_namespace_selector: (.bound_service_account_namespace_selector // "")}' |
  kubectl -n vault exec -i vault-0 -- vault write auth/kubernetes/role/external-secrets -
```

Do not replace the bound service accounts or namespaces. Check ESO Ready after reconciliation; if role access remains denied, inspect the live role and policy, not the secret values.

## 3. Deploy and reconcile

After merging the approved PR:

```bash
flux reconcile source git flux-system -n flux-system
flux reconcile kustomization flux-system -n flux-system
flux reconcile kustomization kong -n flux-system --with-source
flux reconcile kustomization coredns -n flux-system
# If the first reconcile is waiting for ESO, continue with the force-sync below.
flux reconcile kustomization homelable -n flux-system

kubectl -n homelable annotate externalsecret homelable-secrets force-sync="$(date +%s)" --overwrite
kubectl -n homepage annotate externalsecret homepage-homelable force-sync="$(date +%s)" --overwrite
kubectl -n homelable wait --for=condition=Ready externalsecret/homelable-secrets --timeout=120s
kubectl -n homepage wait --for=condition=Ready externalsecret/homepage-homelable --timeout=120s
kubectl -n homelable rollout status deployment/homelable-backend --timeout=300s
kubectl -n homelable rollout status deployment/homelable-frontend --timeout=300s
flux get kustomizations -n flux-system
kubectl -n homelable get pods,pvc,svc,ingress
```

Homepage copies its ConfigMap into an emptyDir at startup, and uses an environment variable for the stats key. Reconcile Homepage, then restart it once its ESO secret is Ready. Gatus should reload the updated config; if not, restart the Gatus deployment after monitoring reconciliation.

```bash
flux reconcile kustomization homepage -n flux-system
kubectl -n homepage wait --for=condition=Ready externalsecret/homepage-homelable --timeout=120s
kubectl -n homepage rollout restart deployment/homepage
kubectl -n homepage rollout status deployment/homepage
flux reconcile kustomization monitoring -n flux-system
```

If setup is performed after merge, only the new Homelable Flux owner should wait for its missing secret. The optional key reference allows existing Homepage to continue starting. Gatus may report Homelable unavailable until setup completes.

## 4. Internal DNS and acceptance

CoreDNS declares the cluster-side record. LAN clients need a local DNS override (Pi-hole or your actual LAN resolver) for homelable.<domain> to the Kong external LAN VIP. Retrieve the values locally; never publish them:

```bash
DOMAIN=$(kubectl -n flux-system get secret flux-domain-vars -o jsonpath='{.data.DOMAIN}' | base64 -d)
KONG_VIP=$(kubectl -n flux-system get secret flux-domain-vars -o jsonpath='{.data.KONG_EXTERNAL_LB_IP}' | base64 -d)
printf 'Local DNS A record: homelable.%s -> %s\n' "$DOMAIN" "$KONG_VIP"
```

Create that local DNS record; do not create a Cloudflare CNAME or tunnel route. Ensure the existing live tunnel has no wildcard/stale route that could expose this host. Kong's route-specific IP restriction permits the documented LAN/cluster sources and Gatus; verify source-IP handling (including trusted forwarded headers) before widening access.

```bash
curl -fsS "https://homelable.$DOMAIN/api/v1/health"
curl -fsS "https://homelable.$DOMAIN/api/v1/auth/config"
# Expect lack of authorization for inventory and stats without a session/key.
curl -sS -o /dev/null -w '%{http_code}\n' "https://homelable.$DOMAIN/api/v1/nodes"
curl -sS -o /dev/null -w '%{http_code}\n' "https://homelable.$DOMAIN/api/v1/stats/summary"
# Ping binary permission check, then verify connectivity to a known permitted LAN device.
kubectl -n homelable exec deploy/homelable-backend -- ping -c 1 -W 1 127.0.0.1
bash scripts/zero-trust-validate.sh --namespace homelable
```

Acceptance checklist:

- Health returns status ok; auth config mode oidc; inventory API denies unauthenticated callers and stats returns 403 without a key.
- Authentik login succeeds for the admin group, denied for an unassigned account; logout works. Confirm browser WebSocket updates and uploads.
- From the backend, OIDC discovery succeeds with TLS verification; DNS and approved LAN scans work. Confirm no outbound Internet, management-VLAN or unrelated namespace reachability.
- Trigger one manual scan of an approved device LAN, approve a discovered device, create a dummy document/floorplan, restart the backend, confirm persistence.
- Gatus has a green Homelable internal health check, Homepage shows mapped/pending counts. No public host declaration, no MCP service, no runtime GitHub writes.
- Back up SQLite and uploads before upgrading; do not treat a live SQLite-file copy as a consistent database backup. Recover from an application-consistent backup or a validated quiesced Longhorn snapshot.
- To pause: suspend the dedicated Flux owner and scale both Homelable deployments to zero. Restore by resuming Flux. To remove: explicitly decide whether to retain/delete namespace and PVC (both are prune-protected); do not delete the PVC for a routine rollback.

Offline checks: run python3 scripts/test-homelable.py (PyYAML), python3 scripts/validate-public-routes.py and the existing render/Terraform CI workflows. Runtime validation requires the live cluster and provisioned secrets. The PR contains no secret values.
