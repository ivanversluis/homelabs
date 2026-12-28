# Kubernetes CLI OIDC (manual activation)

The native client uses a separate public Authentik OAuth2 provider, with device
authorization for headless SSH or authorization code + S256 PKCE using one
strict loopback callback, and refresh tokens. It does not
use Headlamp's confidential secret, a new hostname, a Cloudflare route, an ESO
secret, or an Ansible playbook. Client IDs and issuer URLs are retrieved
privately from the existing Headlamp Secret and the new Authentik provider.

## 1. Before merging (mandatory)

The existing Flux-managed Headlamp binding grants cluster-admin to
`system:authenticated`. Removing this is intentional: it affects *all*
authenticated users and service accounts, not just Headlamp. Do not merge until:

- A certificate-based administrator session on the control plane works
  (`sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes`).
  Keep this break-glass access and an independent SSH session.
- In Authentik **Directory > Groups**, add the intended Headlamp administrator
  to the existing **Headlamp Admins** group; add read-only users to
  **Headlamp Viewers**. Verify the Headlamp provider uses the profile scope
  mapping (which emits groups) and includes claims in ID tokens. Check a fresh
  Headlamp OIDC login and the intended user's group membership/claim before
  proceeding. Application-level access policies and entitlements are unchanged;
  the app must still allow the user. An entitlement is not a group.
- Audit workload dependencies on the broad binding. Check essential controllers
  (Flux, ESO, storage, ingress and monitoring) have their explicit RBAC, and
  record current health privately. If a workload relies on the broad grant,
  correct its specific RBAC first. Do not restore the broad grant as a workaround.

The old Headlamp binding name, roleRef, Flux owner, provider, client ID, callback,
Secret, deployment and service account binding are preserved. The narrower
binding matches the current legacy configuration (no group prefix). The
existing Headlamp service account's custom read role is unchanged for
compatibility; it can read secrets and should be reviewed separately. Neither
human viewer binding uses this custom role: both use Kubernetes' built-in
`view` role.

| Authentik group | Kubernetes group | ClusterRole |
|---|---|---|
| Headlamp Admins | Headlamp Admins | cluster-admin |
| Headlamp Viewers | Headlamp Viewers | view |
| Kubernetes CLI Admins | oidc:kubernetes-cli:Kubernetes CLI Admins | cluster-admin |
| Kubernetes CLI Viewers | oidc:kubernetes-cli:Kubernetes CLI Viewers | view |

## 2. Merge, reconcile GitOps and provision Authentik

Use the existing Terraform deployments root and Semaphore state/workflow.
Do not start a parallel state or apply from a local clone with an empty backend.

From the existing authenticated Terraform runner, on the merged revision:

~~~bash
cd automation/infra-as-code/terraform/deployments
umask 077
terraform init -input=false -lockfile=readonly
terraform validate
terraform plan -out=/tmp/kubernetes-cli.tfplan
~~~

Review the plan privately. Only the new `module.kubernetes-cli` resources
and its sensitive output should be added for a first deployment. For an
already deployed CLI, see the device authorization update below. In particular there must be no
Headlamp provider, secret, application or group changes; no other existing
provider changes; no deletes/replacements on initial provisioning; and no
Cloudflare/Vault changes.
Stop for unexpected changes. Apply the reviewed plan from the same runner/state:

~~~bash
terraform apply /tmp/kubernetes-cli.tfplan
rm -f /tmp/kubernetes-cli.tfplan
~~~

In Authentik, verify **Provider for Kubernetes CLI** is public, per-provider
issuer mode, includes claims in ID tokens, has authorization_code,
refresh_token and device-code grants, exact redirect `http://localhost:8000`, and scopes
openid, profile, email, offline_access. Access token validity is configured
for five minutes and refresh token validity for eight hours. Verify the
application has two enabled, enforced group bindings in ANY mode. Add the
intended named administrator to **Kubernetes CLI Admins** in Directory >
Groups (no automatic membership); optionally add a separate test viewer to
**Kubernetes CLI Viewers**. Use the existing MFA-enforcing authentication
flow; verify MFA on a fresh browser session. Retrieve the new provider's
client ID privately in the Authentik UI, or from the state owner with
`terraform output -raw kubernetes_cli_client_id` (never print in Semaphore
logs). No client secret is needed.

After Flux reconciles, run the following from the certificate-authenticated
control-plane session. Expected results are shown in comments. These checks
test authorization of synthetic identities, not JWT issuance:

~~~bash
kubectl get clusterrolebinding headlamp-oidc-admin headlamp-oidc-viewer \
  kubernetes-cli-oidc-admin kubernetes-cli-oidc-viewer -o yaml

kubectl auth can-i '*' '*' --all-namespaces --as=rbac-headlamp-admin \
  --as-group='Headlamp Admins' --as-group=system:authenticated # yes
kubectl auth can-i list pods -A --as=rbac-headlamp-viewer \
  --as-group='Headlamp Viewers' --as-group=system:authenticated # yes
kubectl auth can-i get secrets -A --as=rbac-headlamp-viewer \
  --as-group='Headlamp Viewers' --as-group=system:authenticated # no
kubectl auth can-i create deployments -n default --as=rbac-headlamp-viewer \
  --as-group='Headlamp Viewers' --as-group=system:authenticated # no

kubectl auth can-i '*' '*' --all-namespaces --as=rbac-cli-admin \
  --as-group='oidc:kubernetes-cli:Kubernetes CLI Admins' --as-group=system:authenticated # yes
kubectl auth can-i list pods -A --as=rbac-cli-viewer \
  --as-group='oidc:kubernetes-cli:Kubernetes CLI Viewers' --as-group=system:authenticated # yes
kubectl auth can-i get secrets -A --as=rbac-cli-viewer \
  --as-group='oidc:kubernetes-cli:Kubernetes CLI Viewers' --as-group=system:authenticated # no
kubectl auth can-i create pods/exec -n default --as=rbac-cli-viewer \
  --as-group='oidc:kubernetes-cli:Kubernetes CLI Viewers' --as-group=system:authenticated # no
kubectl auth can-i list pods -A --as=rbac-unassigned \
  --as-group=system:authenticated # no
kubectl auth can-i '*' '*' --all-namespaces \
  --as=system:serviceaccount:default:default --as-group=system:serviceaccounts \
  --as-group=system:serviceaccounts:default --as-group=system:authenticated # no

kubectl get nodes
kubectl get pods -A
flux get kustomizations -A
~~~

If a negative check returns yes, investigate other bindings/aggregated roles
before exposing the CLI issuer. If an intended admin check fails, fix the
specific group/binding, not the broad binding. Log out/in to Headlamp with
the intended administrator and verify it still displays cluster resources
and permits existing administrative operations; verify a viewer separately.
Only continue when Headlamp and essential controllers are healthy.

## 3. Manually enable both issuers on the control plane

Kubernetes 1.34+ supports the stable structured authentication configuration.
The existing legacy --oidc-* flags must be removed when using
--authentication-config. This is a manual change; no automation is run on
the control plane by Terraform or Flux. Schedule a brief API outage on a
single control plane. Keep SSH and certificate-admin access; do not make
concurrent kubeadm changes.

Fetch the merged repo on a trusted workstation and copy only the reviewed
render template to the control-plane login user's home:

~~~bash
read -r -p "Control-plane SSH target (user@host): " CONTROL_PLANE
scp infra/kubernetes-cli/authentication-config.jq "$CONTROL_PLANE:~/authentication-config.jq"
~~~

On the control-plane SSH session (first record the template path from the
login user's home, then become root):

~~~bash
TEMPLATE="$HOME/authentication-config.jq"
sudo install -m 0600 "$TEMPLATE" /root/kubernetes-oidc-render.jq
sudo -i
export KUBECONFIG=/etc/kubernetes/admin.conf
umask 077

kubectl get --raw='/readyz'
kubectl get nodes
grep -- '--oidc-' /etc/kubernetes/manifests/kube-apiserver.yaml
~~~

This runbook assumes the four legacy OIDC flags (issuer, client ID,
preferred_username, groups), no custom prefix/CA/other OIDC flags and no
existing authentication-config argument. If different, stop and adapt
the mapping to preserve the running behavior. Confirm the standard existing
kubeadm PKI directory is mounted at the same path inside the API server
container. The configuration is placed in a subdirectory of this existing
read-only mount, so no additional static-pod volume is needed:

~~~bash
kubectl -n kube-system get pods -l component=kube-apiserver -o json |
  jq -e '.items | length == 1'
kubectl -n kube-system get pods -l component=kube-apiserver -o json |
  jq -e '.items[0].spec as $s |
    any($s.containers[] | select(.name=="kube-apiserver") | .volumeMounts[];
         .mountPath=="/etc/kubernetes/pki" and
         (.name as $n | any($s.volumes[]; .name==$n and .hostPath.path=="/etc/kubernetes/pki")))'
~~~

If the mount check fails, stop; do not install the new flag without a valid
mount. Take backups outside the static-pod directory and get both current
issuers/audiences (no client secrets):

~~~bash
BACKUP=$(mktemp -d /root/kubernetes-oidc.XXXXXX)
cp -a /etc/kubernetes/manifests/kube-apiserver.yaml "$BACKUP/kube-apiserver.yaml"
kubectl -n kube-system get cm kubeadm-config -o json > "$BACKUP/kubeadm-config.json"
jq -j '.data.ClusterConfiguration' "$BACKUP/kubeadm-config.json" > "$BACKUP/ClusterConfiguration.yaml"

HEADLAMP_ISSUER=$(kubectl -n headlamp get secret headlamp-oidc \
  -o jsonpath='{.data.idp-issuer-url}' | base64 -d)
HEADLAMP_CLIENT_ID=$(kubectl -n headlamp get secret headlamp-oidc \
  -o jsonpath='{.data.client-id}' | base64 -d)
CLI_ISSUER="$(printf '%s' "$HEADLAMP_ISSUER" | sed 's@headlamp/$@kubernetes-cli/@')"
read -r -p "Kubernetes CLI public client ID: " CLI_CLIENT_ID

grep -F -- "--oidc-issuer-url=$HEADLAMP_ISSUER" "$BACKUP/kube-apiserver.yaml"
grep -F -- "--oidc-client-id=$HEADLAMP_CLIENT_ID" "$BACKUP/kube-apiserver.yaml"
~~~

The flags must match the Headlamp Secret. Check discovery from the master and
the signing keys over verified TLS (no -k):

~~~bash
(
  set -euo pipefail
  for ISSUER in "$HEADLAMP_ISSUER" "$CLI_ISSUER"; do
    JWKS=$(curl -fsS --max-time 15 "$ISSUER.well-known/openid-configuration" |
      jq -er --arg issuer "$ISSUER" 'select(.issuer==$issuer) | .jwks_uri | select(startswith("https://"))')
    curl -fsS --max-time 15 "$JWKS" | jq -e '.keys | length > 0'
  done

  jq -n --arg headlamp_issuer "$HEADLAMP_ISSUER" \
    --arg headlamp_client_id "$HEADLAMP_CLIENT_ID" \
    --arg cli_issuer "$CLI_ISSUER" --arg cli_client_id "$CLI_CLIENT_ID" \
    -f /root/kubernetes-oidc-render.jq > "$BACKUP/authentication.json"

  jq -e '.jwt | length == 2' "$BACKUP/authentication.json"
)
~~~

Stop on failure. Review the rendered JSON locally; it contains private runtime
metadata, never commit it. The renderer preserves the legacy Headlamp username
prefix (issuer plus #), unprefixed groups and original audience; it rejects
reserved and CLI-prefixed Headlamp groups. The new issuer has its own audience
and prefixed groups; a CLI group is mandatory, enforced by a CEL user validation
rule on the typed, mapped groups after claim mapping. Do not iterate directly
on the untyped JWT groups claim: the v1.36 API server rejects that expression
at startup. The API server will still
accept certificate and service-account authentication.

Before touching the live static manifest, run the real API server CEL
compilation regression test on an isolated workstation (not the control plane).
Obtain the official kube-apiserver binary matching the cluster version, verify
its published checksum, and point the test at that executable:

~~~bash
read -r -p "Verified kube-apiserver binary (absolute path): " KUBE_APISERVER_BINARY
export KUBE_APISERVER_BINARY
python3 infra/kubernetes-cli/tests/test_oidc_contract.py OidcContract.test_runtime_cel_compilation
~~~

The test uses synthetic loopback issuers and no working etcd; it must reach
OIDC initialization without an authentication configuration error. It checks
the renderer against the actual API server's CEL compiler, not live issuer
reachability, readiness, or RBAC. Stop if it fails or cannot be run. For an
initial migration or an API server version change, also test the configuration
on a non-production API server with independent etcd. Do not point test
processes at production storage.

Prepare the static pod and persistent kubeadm configuration before activating:

~~~bash
sed -E \
  -e 's|^([[:space:]]*-[[:space:]]+)--oidc-issuer-url=.*$|\1--authentication-config=/etc/kubernetes/pki/oidc/authentication.json|' \
  -e '/^[[:space:]]*-[[:space:]]+--oidc-(client-id|username-claim|groups-claim)=/d' \
  "$BACKUP/kube-apiserver.yaml" > "$BACKUP/kube-apiserver-next.yaml"

diff -u "$BACKUP/kube-apiserver.yaml" "$BACKUP/kube-apiserver-next.yaml"
grep -n -- '--authentication-config=' "$BACKUP/kube-apiserver-next.yaml"
# Must show exactly one new flag and no remaining --oidc-* flags:
grep -- '--oidc-' "$BACKUP/kube-apiserver-next.yaml" || true

cp "$BACKUP/ClusterConfiguration.yaml" "$BACKUP/ClusterConfiguration-next.yaml"
nano "$BACKUP/ClusterConfiguration-next.yaml"
~~~

In the staged kubeadm file, under apiServer.extraArgs replace only the four
OIDC name/value entries with this one, preserving unrelated existing arguments
and all other configuration:

~~~yaml
apiServer:
  extraArgs:
    - name: authentication-config
      value: /etc/kubernetes/pki/oidc/authentication.json
~~~

Then validate and inspect the diff. This validates kubeadm configuration,
not the JWT configuration at runtime:

~~~bash
kubeadm config validate --config "$BACKUP/ClusterConfiguration-next.yaml"
diff -u "$BACKUP/ClusterConfiguration.yaml" "$BACKUP/ClusterConfiguration-next.yaml"
kubectl create --dry-run=client -f "$BACKUP/kube-apiserver-next.yaml" -o name
~~~

Stop on any unexpected change or error. Install the rendered local file and
atomically replace the static manifest only after reviewing both staged files:

~~~bash
(
  set -euo pipefail
  test ! -e /etc/kubernetes/pki/oidc/authentication.json
  test "$(grep -c -- '--oidc-' "$BACKUP/kube-apiserver.yaml")" -eq 4
  test "$(grep -c -E 'name: authentication-config[[:space:]]*$' "$BACKUP/ClusterConfiguration-next.yaml")" -eq 1
  if grep -q -E 'name: oidc-' "$BACKUP/ClusterConfiguration-next.yaml"; then exit 1; fi
  kubeadm config validate --config "$BACKUP/ClusterConfiguration-next.yaml"
  test "$(grep -c -- '--authentication-config=' "$BACKUP/kube-apiserver-next.yaml")" -eq 1
  if grep -q -- '--oidc-' "$BACKUP/kube-apiserver-next.yaml"; then exit 1; fi
  cmp "$BACKUP/kube-apiserver.yaml" /etc/kubernetes/manifests/kube-apiserver.yaml
  install -d -m 0700 /etc/kubernetes/pki/oidc
  install -m 0600 "$BACKUP/authentication.json" /etc/kubernetes/pki/oidc/authentication.json
  install -m 0600 "$BACKUP/kube-apiserver-next.yaml" /etc/kubernetes/kube-apiserver-oidc-next.yaml
  mv /etc/kubernetes/kube-apiserver-oidc-next.yaml /etc/kubernetes/manifests/kube-apiserver.yaml
)

sleep 30
kubectl --request-timeout=5s get --raw='/readyz?verbose'
kubectl -n kube-system get pods -l component=kube-apiserver
kubectl get nodes
~~~

Allow a few minutes for readiness. Check the actual mirror pod has the new
flag (not the previous API server instance):

~~~bash
kubectl -n kube-system get pods -l component=kube-apiserver -o json |
  jq -e 'any(.items[].spec.containers[] | select(.name=="kube-apiserver") | .command[];
         .=="--authentication-config=/etc/kubernetes/pki/oidc/authentication.json")'
~~~

If readiness does not recover, investigate the kubelet/CRI logs privately or
restore the backup manifest (see rollback below). Readiness alone is not proof
that both JWT authenticators have initialized: check API server logs privately
for OIDC discovery/JWKS/configuration errors, then recheck Headlamp with a
fresh login before persisting kubeadm. Once ready, persist the already-reviewed
kubeadm file; stop if another actor changed the ConfigMap:

~~~bash
(
  set -euo pipefail
  kubectl -n kube-system get cm kubeadm-config -o json |
    jq -j '.data.ClusterConfiguration' > "$BACKUP/ClusterConfiguration-current.yaml"
  cmp "$BACKUP/ClusterConfiguration.yaml" "$BACKUP/ClusterConfiguration-current.yaml"
  jq -Rs '{data:{ClusterConfiguration:.}}' "$BACKUP/ClusterConfiguration-next.yaml" \
    > "$BACKUP/kubeadm-patch.json"
  kubectl -n kube-system patch cm kubeadm-config --type merge \
    --patch-file "$BACKUP/kubeadm-patch.json"
)
~~~

### Rollback (only if needed)

Restore the backup manifest with the previously working Headlamp flags, wait
for API readiness, and if the kubeadm ConfigMap was changed in this operation,
restore only its prior ClusterConfiguration:

~~~bash
install -m 0600 "$BACKUP/kube-apiserver.yaml" /etc/kubernetes/kube-apiserver-oidc-rollback.yaml
mv /etc/kubernetes/kube-apiserver-oidc-rollback.yaml /etc/kubernetes/manifests/kube-apiserver.yaml
# Wait for API readiness before the next command; only run if persistence was applied.
# Ensure no other kubeadm configuration was changed concurrently.
jq -Rs '{data:{ClusterConfiguration:.}}' "$BACKUP/ClusterConfiguration.yaml" \
  > "$BACKUP/kubeadm-rollback-patch.json"
kubectl -n kube-system patch cm kubeadm-config --type merge \
  --patch-file "$BACKUP/kubeadm-rollback-patch.json"
~~~

No broad RBAC regrant is required for this rollback.

## 4. Debian workstation (after the new issuer is trusted)

Run as the normal workstation user, not root. Install the pinned plugin
if not already installed. Check the release archive against the Krew index
(AMD64 shown; use the corresponding published ARM64 asset/checksum for ARM64).

~~~bash
sudo apt update
sudo apt install -y curl unzip jq ca-certificates
(
  set -euo pipefail
  test "$(dpkg --print-architecture)" = amd64
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  cd "$tmp"
  curl -fL -o kubelogin.zip https://github.com/int128/kubelogin/releases/download/v1.36.5/kubelogin_linux_amd64.zip
  echo '7be27e33aa15ff05c951037e504c45714581f84e7e261a70cb6707bc7e3138c4  kubelogin.zip' | sha256sum -c -
  unzip kubelogin.zip
  sudo install -m 0755 kubelogin /usr/local/bin/kubectl-oidc_login
)
kubectl oidc-login --version
~~~

Reuse only the cluster URL and verified CA from the expired kubeconfig, not
its credentials. Create a new config without overwriting the old one.
Use an absolute existing kubeconfig path at the prompt.

~~~bash
read -r -p "Existing kubeconfig path: " OLD
NEW="$HOME/.kube/kubernetes-cli-oidc.json"
(
  set -euo pipefail
  umask 077
  test ! -e "$NEW"
  TMP=$(mktemp "$HOME/.kube/oidc-config.XXXXXX")
  trap 'rm -f "$TMP"' EXIT
  kubectl --kubeconfig="$OLD" config view --raw --minify --flatten -o json |
    jq -e 'select(.clusters | length == 1) |
      select(.clusters[0].cluster["insecure-skip-tls-verify"] != true) |
      {apiVersion:"v1",kind:"Config",clusters:.clusters,users:[],contexts:[],"current-context":""}' > "$TMP"
  mv "$TMP" "$NEW"
)

read -r -p "Kubernetes CLI issuer URL (from discovery): " CLI_ISSUER
read -r -p "Kubernetes CLI public client ID: " CLI_CLIENT_ID
curl -fsS --max-time 15 "$CLI_ISSUER.well-known/openid-configuration" |
  jq -e --arg issuer "$CLI_ISSUER" 'select(.issuer==$issuer) | {issuer,authorization_endpoint,token_endpoint}'
CLUSTER=$(jq -er '.clusters[0].name' "$NEW")

kubectl --kubeconfig="$NEW" config set-credentials kubernetes-cli-oidc \
  --exec-command=kubectl \
  --exec-api-version=client.authentication.k8s.io/v1 \
  --exec-interactive-mode=IfAvailable \
  --exec-arg=oidc-login --exec-arg=get-token \
  --exec-arg="--oidc-issuer-url=$CLI_ISSUER" \
  --exec-arg="--oidc-client-id=$CLI_CLIENT_ID" \
  --exec-arg=--oidc-extra-scope=profile \
  --exec-arg=--oidc-extra-scope=email \
  --exec-arg=--oidc-extra-scope=offline_access \
  --exec-arg=--oidc-pkce-method=S256 \
  --exec-arg=--grant-type=authcode \
  --exec-arg=--listen-address=127.0.0.1:8000 \
  --exec-arg=--oidc-redirect-url=http://localhost:8000 \
  --exec-arg=--skip-open-browser

kubectl --kubeconfig="$NEW" config set-context kubernetes-cli \
  --cluster="$CLUSTER" --user=kubernetes-cli-oidc --namespace=default
kubectl --kubeconfig="$NEW" config use-context kubernetes-cli
chmod 600 "$NEW"
~~~

### Headless SSH terminals: device authorization (no forwarding)

For headless or browser-based SSH sessions, prefer OAuth device authorization.
The dedicated CLI provider also permits the device-code grant; the original
authorization-code and refresh-token grants, strict loopback redirect, group
bindings and issuer/audience stay unchanged. No API server change is needed.

For an existing deployment, review the Terraform plan using the established
Semaphore state. Only the CLI provider grant-patch `terraform_data` resource
should be replaced to run the grant update. Do not accept replacement of
the provider or changes to Headlamp, other providers, or Cloudflare.

In the Authentik Admin UI, verify the CLI provider has the **Device code**
grant in addition to the two existing grants. The active Authentik brand
must have a device code flow assigned. If it has an existing suitable flow,
retain it. Otherwise create a flow with designation **Stage Configuration**
and **Require authentication**, then select it under **System > Brands >
Default code flow**. This brand-wide prerequisite is a manual administrator
decision, not managed by the CLI Terraform module. Preserve existing
authentication and MFA policies; verify fresh MFA and app membership checks.
See the [official device flow guide](https://docs.goauthentik.io/add-secure-apps/providers/oauth2/device_code/).

Before converting the local kubeconfig, confirm discovery advertises a
device authorization endpoint over HTTPS. On the SSH VM, with the original
CLI kubeconfig created above. Use `kubectl config view -o json` to normalize
the file: kubectl writes YAML even when the file has a .json suffix.

~~~bash
NEW="$HOME/.kube/kubernetes-cli-oidc.json"
CLI_ISSUER=$(kubectl --kubeconfig="$NEW" config view -o json |
  jq -er '.users[] | select(.name=="kubernetes-cli-oidc") |
    .user.exec.args[] | select(startswith("--oidc-issuer-url=")) |
    ltrimstr("--oidc-issuer-url=")') &&
curl -fsS --connect-timeout 5 --max-time 15 \
  "${CLI_ISSUER%/}/.well-known/openid-configuration" |
  jq -e '{issuer,device_authorization_endpoint} |
    select(.device_authorization_endpoint | type == "string" and startswith("https://"))'
~~~

If discovery fails or the endpoint is absent, resolve the provider/brand
configuration or network/TLS issue first. Keep the existing kubeconfig
and prepare a separate device-login context file with a dedicated token
cache. No listener or callback forwarding is needed:

~~~bash
DEV="$HOME/.kube/kubernetes-cli-device.json"
(
  set -euo pipefail
  umask 077
  test ! -e "$DEV"
  TMP=$(mktemp "$HOME/.kube/device-config.XXXXXX")
  trap 'rm -f "$TMP"' EXIT
  kubectl --kubeconfig="$NEW" config view --raw --flatten -o json |
  jq -e --arg cache "$HOME/.kube/cache/oidc-login-device" '
    if any(.users[]; .name == "kubernetes-cli-oidc" and (.user.exec.args | type == "array"))
    then .users |= map(
      if .name == "kubernetes-cli-oidc" then
        .user.exec.args |= (
          map(select(
            (startswith("--grant-type=") or startswith("--listen-address=") or
             startswith("--oidc-redirect-url=") or startswith("--oidc-pkce-method=") or
             startswith("--token-cache-dir=") or . == "--skip-open-browser") | not
          )) + ["--grant-type=device-code", "--skip-open-browser", "--token-cache-dir=" + $cache]
        )
      else . end
    )
    else error("Expected CLI exec credentials") end' > "$TMP"
  mv "$TMP" "$DEV"
)
kubectl --kubeconfig="$DEV" auth whoami
kubectl --kubeconfig="$DEV" get nodes
kubectl --kubeconfig="$DEV" auth can-i create pods/exec -n vault
~~~

Open the verification URL in the displayed terminal output, approve only
the authentication request you just initiated, and complete login/MFA.
Keep the SSH session open while the plugin polls. Never share a device
code or the verification URL. Verify intended administrator access,
viewer secret/exec denial, non-member rejection, refresh after expiry,
and Headlamp login. When these checks pass, use the device kubeconfig as
the persistent KUBECONFIG path instead of the loopback file. Do not continue
to the loopback SSH forwarding steps below when using device authorization.

### Loopback login fallback

On your browser-capable workstation, open a separate SSH session forwarding
local loopback port 8000 to Debian's loopback (do not bind publicly):

~~~bash
read -r -p "Debian SSH target (user@host): " DEBIAN_SSH_TARGET
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8000:127.0.0.1:8000 "$DEBIAN_SSH_TARGET"
~~~

Back in the Debian shell run:

~~~bash
kubectl --kubeconfig="$NEW" auth whoami
kubectl --kubeconfig="$NEW" get nodes
kubectl --kubeconfig="$NEW" auth can-i create pods/exec -n vault
~~~

Open the printed authorization URL in your workstation browser, complete
Authentik authentication/MFA, and let the browser callback cross the SSH
forward. Do not paste the URL, token or cache contents into logs / GitHub.
Check the returned username/group is the CLI-prefixed identity. The admin
should be allowed to exec into Vault pods; a viewer must not. Retry from
a fresh viewer account with a separate user/token cache to prove viewer and
non-member denial, and recheck Headlamp. Test automatic refresh after the
initial token expires (wait beyond its configured lifetime); no browser
prompt should be required while the refresh grant remains valid. Reauthentication
is expected when the refresh token/session expires or is revoked.

For the loopback fallback, switch permanently only after successful validation:

~~~bash
export KUBECONFIG="$NEW"
kubectl get nodes
~~~

Replace any existing KUBECONFIG assignment in your shell startup file with
the new path. Keep the old file solely as rollback metadata until no longer
needed; remove the expired credential when safe. The plugin caches tokens
locally under the user's cache directory; protect it like a password and do
not copy it to other machines or CI. Use `kubectl oidc-login clean` to clear
the local cache when signing out (also revoke the IdP session/grant as needed).
Kubernetes/Vault permissions are separate; proceed with Vault Platform Admin
only after CLI authentication and Kubernetes RBAC are confirmed.

## Offline validation

From the repository root with Python, PyYAML and jq:

~~~bash
python3 infra/kubernetes-cli/tests/test_oidc_contract.py
kustomize build infra/headlamp
kustomize build infra/kubernetes-cli
kustomize build compute/eliteboxes > /tmp/eliteboxes-render.yaml
(cd automation/infra-as-code/terraform/deployments &&
  terraform init -backend=false -lockfile=readonly && terraform validate)
~~~

Offline checks are not a substitute for the live RBAC/Headlamp/refresh
acceptance matrix above.

References: [Kubernetes authentication](https://kubernetes.io/docs/reference/access-authn-authz/authentication/),
[Authentik OAuth2](https://docs.goauthentik.io/add-secure-apps/providers/oauth2/),
[kubelogin usage](https://github.com/int128/kubelogin/blob/master/docs/usage.md),
[Krew pinned release](https://github.com/kubernetes-sigs/krew-index/blob/master/plugins/oidc-login.yaml).
