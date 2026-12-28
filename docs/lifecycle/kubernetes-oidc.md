# Kubernetes API authentication lifecycle and headless administration

This runbook complements [Kubernetes CLI OIDC](../../infra/kubernetes-cli/README.md)
and [KubeVirt](../kubevirt.md). Keep identity, transport and authorization
separate. Git declares the renderer, RBAC, network policy and Terraform
provider; the kubeadm host owns the static Pod and authentication file.
No domain, credentials, JWTs, device codes or resolved configuration belong
in Git or Semaphore logs.

## Desired state and dependencies

- Headlamp keeps its confidential client, application and verified TLS;
  its existing issuer username prefix and unprefixed groups are preserved.
- The separate Kubernetes CLI public client uses its own issuer and audience,
  prefixed identities and groups, and requires a CLI Admin or Viewer group.
  The renderer uses typed mapped user groups for CEL validation. Do not iterate
  directly over dynamic JWT group claims; the API server can fail to start.
- Kubernetes accepts certificate-based break-glass and normal service-account
  authentication independently. Never bind cluster-admin to system:authenticated.
- Authentik application admission and explicit group membership are separate
  from Kubernetes RBAC. Headlamp Admins and Kubernetes CLI Admins receive
  cluster-admin; the corresponding Viewer groups receive built-in view.
  Use named operator accounts with MFA, not the identity provider's emergency
  default admin account for routine operations.
- Authentik provider lifecycle is Terraform-owned. Apply the dedicated public
  CLI provider/device grant change through the existing state owner, review
  the plan for unrelated changes, and use an MFA-enforcing device-code flow
  on the Authentik brand. Keep authorization-code/S256 and refresh support,
  one strict loopback redirect and existing Headlamp settings. Review PR #524
  for declarative device-grant support; do not assume an unmerged PR is applied.
- The KubeVirt management VM uses masquerade networking and DHCP supplied
  CoreDNS. Its SSH LoadBalancer address is not the VM's guest NIC address.
  CoreDNS resolves auth.${DOMAIN} to the Kong ClusterIP. Calico sees the
  destination after Service DNAT: the Kong proxy listens on TCP 8443.
  The VM policy matches only the Debian virt-launcher and Kong proxy pods,
  not CDI importer pods, other VMs or LAN DNS. Existing Kong ingress permits
  in-cluster proxy traffic. L3/L4 policy cannot restrict HTTPS to one host
  routed by Kong; application access controls remain required.
- The initial API migration replaces the four legacy OIDC flags with
  `--authentication-config=/etc/kubernetes/pki/oidc/authentication.json`.
  The existing read-only PKI mount avoids a new static-pod volume.
  Persist the same argument under kubeadm v1beta4 `apiServer.extraArgs`
  separately, or kubeadm upgrades can regenerate the old arguments.

## Ansible control-plane inventory and reconciliation

Use the existing control-tower SSH certificate route and exact control-plane
inventory limit. The remote node needs Python with PyYAML (Arch package
`python-yaml`), jq, curl, kubectl and kubeadm. The playbooks do not install
packages, change Terraform, rotate credentials, apply RBAC, restart VMs or
change DNS. Keep an independent SSH/console and working certificate admin.

From the repo's Ansible directory:

```bash
cd automation/ansible
read -rp 'Exact control-plane inventory hostname: ' CONTROL_PLANE
ansible-playbook playbooks/102-kubernetes-oidc-inventory.yml --limit "$CONTROL_PLANE"
ansible-playbook playbooks/103-kubernetes-oidc-configure.yml --limit "$CONTROL_PLANE"
```

Inventory reports whether the static and live API commands agree, whether
runtime configuration matches the reviewed renderer, and whether kubeadm
persistence matches. It also checks the four expected OIDC RBAC bindings and
rejects a direct system:authenticated cluster-admin binding before any mutation.
This does not replace effective authorization tests. The second playbook defaults to **plan**: it additionally
checks exact issuer discovery and signing keys over trusted TLS and validates
the proposed kubeadm configuration. Output is status only, not a raw diff.
Inspect private configuration directly on the node if the status indicates
drift. The current Headlamp public metadata comes from its existing Secret
(specific fields only); the CLI public client ID is taken from the matching
existing structured authenticator. For first-time migration or intentional
CLI audience change, supply the public client ID through protected runner
environment variable `OIDC_CLI_CLIENT_ID`. Never enter secret values or
publish output. The shared renderer is
[authentication-config.jq](../../infra/kubernetes-cli/authentication-config.jq).

### Already-working API server: persist only

If inventory reports structured runtime and `renderer_matches: true`, do not
restart the API server. If kubeadm does not match, validate fresh Headlamp
and device-code logins, certificate admin and the RBAC negative tests in the
CLI runbook, then run:

```bash
OIDC_ACTION=persist OIDC_APPLY=yes OIDC_APPROVED_NODE="$CONTROL_PLANE" \
  OIDC_RECOVERY_CONFIRMED=yes OIDC_LOGINS_CONFIRMED=yes \
  ansible-playbook playbooks/103-kubernetes-oidc-configure.yml --limit "$CONTROL_PLANE"
```

In Semaphore put these controls in a protected task environment, not the
repository. This mode changes only ClusterConfiguration, checks the
ConfigMap resourceVersion atomically before patching, and validates the
result. It is a no-op if already matched. Run inventory again after any
kubeadm upgrade.

### Intentional runtime migration or change

Use the reviewed renderer, first execute the plan, and inspect any drift.
Before approval, run the real version-matched kube-apiserver CEL regression
test from the CLI runbook and validate the candidate against an isolated API
server with its own etcd. Do not use production etcd for tests. The
`OIDC_RUNTIME_TESTED` flag confirms this independent operator gate; Ansible
cannot prove that the external test was run. Changes require a maintenance
window because the single control plane restarts.

```bash
OIDC_ACTION=configure OIDC_APPLY=yes OIDC_APPROVED_NODE="$CONTROL_PLANE" \
  OIDC_RECOVERY_CONFIRMED=yes OIDC_RUNTIME_TESTED=yes \
  ansible-playbook playbooks/103-kubernetes-oidc-configure.yml --limit "$CONTROL_PLANE"
```

The play rejects mixed/unrecognized flags, unexpected mount layouts,
unexpected issuer sets, and multi-control-plane runs. It backs up the source
manifest, existing authentication JSON (if any) and kubeadm ConfigMap to a
root-only directory outside the watched static-pod directory. It stages
and atomically renames the candidate, forces a new mirror Pod on real runtime
changes, polls exact live arguments/revision, API readiness and all nodes,
and attempts rollback on failure. If rollback cannot be verified, use
independent console and the printed backup directory; never add a second
manifest to the watched directory. No kubeadm persistence is performed in
this mode. An unchanged runtime is a no-op. Do not run these playbooks
concurrently with kubeadm or other authentication maintenance.

Readiness is not proof of OIDC or RBAC; after a successful change log into
Headlamp freshly, test the CLI separately, verify RBAC and essential workload
health, then run the separately approved persist action. If either login
fails, stop and restore the known-good runtime files if necessary.

### Independent manual rollback

Use the actual backup directory printed by the run, after verifying the
current state and that no concurrent operator changes would be lost. In an
independent root shell:

```bash
read -rp 'Verified recovery backup directory: ' BACKUP
test -f "$BACKUP/kube-apiserver.yaml" || exit 1
if test -f "$BACKUP/authentication.json"; then
  install -m 0600 "$BACKUP/authentication.json" /etc/kubernetes/pki/oidc/authentication.json
fi
install -m 0600 "$BACKUP/kube-apiserver.yaml" /etc/kubernetes/kube-apiserver-rollback.yaml
mv /etc/kubernetes/kube-apiserver-rollback.yaml /etc/kubernetes/manifests/kube-apiserver.yaml
kubectl --kubeconfig=/etc/kubernetes/admin.conf --request-timeout=5s get --raw='/readyz?verbose'
kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes
```

Wait for API readiness; if rolling back an already-persisted configuration,
review the saved and live ClusterConfiguration privately and restore only
that data key with a resourceVersion-tested patch. Do not restore an entire
stale ConfigMap wholesale or regrant broad cluster-admin.

## Headless Debian VM / Termix device login

Reconcile the VM NetworkPolicy through Flux. Confirm the DNS path using
`getent ahostsv4 "auth.<domain>"` (replace the placeholder privately).
Keep CoreDNS; direct Pi-hole LAN DNS is not required. The VM's public
internet-only rule excludes private destinations. The dedicated TCP 8443
rule is needed for internal Kong access. A discovery timeout points to
transport; an OAuth rejection after discovery points to provider or claims.

Follow the CLI runbook to install the pinned verified kubelogin release and
create the public-client exec kubeconfig with the trusted cluster CA.
Use the separate device config once the provider supports the device grant;
the same protected client metadata and profile/email/offline_access scopes
are reused, without copying a token or a client secret.

```bash
NEW="$HOME/.kube/kubernetes-cli-oidc.json"
DEV="$HOME/.kube/kubernetes-cli-device.json"
CLI_ISSUER=$(
  kubectl --kubeconfig="$NEW" config view -o json |
    jq -er '.users[] | select(.name=="kubernetes-cli-oidc") |
      .user.exec.args[] | select(startswith("--oidc-issuer-url=")) |
      ltrimstr("--oidc-issuer-url=")'
)
curl -fsS --connect-timeout 5 --max-time 15 \
  "${CLI_ISSUER%/}/.well-known/openid-configuration" |
  jq -e --arg issuer "$CLI_ISSUER" 'select(.issuer==$issuer) |
    {issuer,device_authorization_endpoint: (.device_authorization_endpoint |
    select(type=="string" and startswith("https://")))}'
(
  set -euo pipefail
  umask 077
  test ! -e "$DEV"
  TMP=$(mktemp "$HOME/.kube/device-config.XXXXXX")
  trap 'rm -f "$TMP"' EXIT
  kubectl --kubeconfig="$NEW" config view --raw --flatten -o json |
    jq --arg cache "$HOME/.kube/cache/oidc-login-device" '
      (.users[] | select(.name=="kubernetes-cli-oidc") | .user.exec.args) |= (
        map(select((startswith("--grant-type=") or startswith("--listen-address=") or
          startswith("--oidc-redirect-url=") or startswith("--oidc-pkce-method=") or
          startswith("--token-cache-dir=") or .=="--skip-open-browser") | not))
        + ["--grant-type=device-code","--skip-open-browser","--token-cache-dir="+$cache]
      )' > "$TMP"
  mv "$TMP" "$DEV"
)
```

If the device config already exists, skip creation; do not overwrite it.
Then:

```bash
export KUBECONFIG="$HOME/.kube/kubernetes-cli-device.json"
chmod 600 "$KUBECONFIG"
kubectl auth whoami
kubectl get nodes
kubectl auth can-i '*' '*' --all-namespaces
```

Open the URL from kubelogin on a trusted browser and approve the device
prompt only for the session you personally initiated. Complete MFA. No
SSH port forward is required. Expect a CLI-prefixed identity, the intended
CLI group, and admin authorization only for the Admin group. Repeat with
a separate viewer account/cache and expect reads but no secrets, writes
or pod exec. Check Headlamp independently. Re-run after the initial ID
token expires; refresh should work without interactive login until the
refresh/session expires. The cached tokens are sensitive; do not copy
them, print them or use this human session for automation. On a shared
VM, use individual Unix accounts. Remove the local device cache and
revoke the provider session if signing out.

After successful checks, replace the obsolete KUBECONFIG export in the
user's existing shell startup configuration; do not overwrite unrelated
contexts. Keep certificate-based emergency access on the control plane.

## Vault follows Kubernetes authorization

Kubernetes admin gives permission to reach/exec into the Vault Pod, not
Vault administrative permissions. Follow [Vault privileged access](../../infra/vault/oidc/privileged-access.md)
for distinct named, temporary admin entitlement, claim-only probe, MFA,
expiry/denial tests and separate role activation. Do not grant the built-in
root policy or bind a standing platform-admin entitlement.
