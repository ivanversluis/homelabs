# Termix Homelab runbook

## Upstream

- [Termix documentation](https://docs.termix.site/)
- [Source repository](https://github.com/Termix-SSH/Termix)
- [Upgrade instructions](https://docs.termix.site/install/updating/)
- [Backup and restore](https://docs.termix.site/install/backup/)
- [Server requirements](https://docs.termix.site/install/)
- [Required bridge release: 2.9.1](https://github.com/Termix-SSH/Termix/releases/tag/release-2.9.1-tag)
- [Target release: 26.12.2](https://github.com/Termix-SSH/Termix/releases/tag/v26.12.2)

## Deployment

The Kubernetes deployment is managed by the dedicated Flux Kustomization
`termix`. It keeps the existing ClusterIP service on TCP/3000, Kong ingress,
Cloudflare tunnel routing, Authentik OIDC settings (including the legacy
callback), Vault-backed ExternalSecret and Longhorn PVC mounted at `/app/data`.
The legacy Docker Compose file is not part of this Flux deployment; do not
assume its image tag reflects the Kubernetes database version.

## Staged upgrade from 2.0.0 to 26.12.2

Do **not** skip 2.9.1. Termix 26.10 and later refuse databases originating from
2.8 or older that have not been opened by 2.9. The bridge migrates features
into plugins; some user-specific encrypted data is migrated only when that
user signs in. This requires two separately reconciled GitOps revisions.

| Stage | Image | Gate |
| --- | --- | --- |
| 1 ([PR #527](https://github.com/ivanversluis/homelabs/pull/527)) | `ghcr.io/lukegus/termix:2.9.1` | Back up the data, verify volume capacity, then deploy and sign in as every existing user |
| 2 (final-version change) | `ghcr.io/termix-ssh/termix:26.12.2` | Only after stage 1 acceptance and another verified backup |

### Before merging stage 1

Use a separate management session (not a shell inside Termix), since the
single-replica Recreate deployment will be unavailable during migration.
Check worker disk capacity in Longhorn before reserving extra space, and
ensure the current PVC is healthy and can be expanded. The
`longhorn-worker` StorageClass supports expansion and uses two replicas.
The PVC starts at 500 MiB (`500Mi` in Kubernetes quantities), rather than
expanding to 2 GiB. This is a compact allocation; upstream recommends 5 GB for
a general server. Verify sufficient room for data, backup copies and plugins,
and monitor usage. Never shrink or recreate the PVC. If its live request is
already larger than 500 MiB, update the desired size to match or exceed it
before proceeding.

```bash
kubectl -n termix get deployment termix -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n termix get pvc termix-pvc
kubectl -n termix exec deploy/termix -- df -h /app/data
kubectl get storageclass longhorn-worker
kubectl top nodes
```

Confirm the image is still the pre-2.9 release. To avoid a migration starting
during an asynchronous PVC resize, temporarily suspend the Termix Flux
Kustomization, quiesce Termix, and make a verified Longhorn volume backup to
the configured backup target using the Longhorn UI. Back up the entire
`/app/data`, not only the database; it contains the encryption keys as well.
Retain the backup securely outside the pod and do not publish its contents.

```bash
flux suspend kustomization termix -n flux-system
kubectl -n termix scale deployment termix --replicas=0
kubectl -n termix get pods -l app=termix
```

Wait until no Termix pods remain; perform and verify the backup before
continuing. If needed, expand the existing PVC in place to the exact size
in this change. Do not patch if the live request is already 500 MiB.

```bash
kubectl -n termix patch pvc termix-pvc --type=merge \
  -p '{"spec":{"resources":{"requests":{"storage":"500Mi"}}}}'
kubectl -n termix scale deployment termix --replicas=1
kubectl -n termix rollout status deployment/termix --timeout=5m
kubectl -n termix get pvc termix-pvc
kubectl -n termix exec deploy/termix -- df -h /app/data
```

Verify the requested **and actual filesystem** capacity before proceeding.
If resize or backup fails, stop and resolve it; keep the old image and do
not resume reconciliation against the old smaller PVC specification.
If there is insufficient free space for the existing data, migration backup
and plugins, increase the capacity in Git before continuing.

### Deploy the bridge

After the stage 1 PR is merged and the Flux source contains that revision,
resume and reconcile:

```bash
flux reconcile source git flux-system -n flux-system
flux get sources git flux-system -n flux-system
# Verify the reported main revision includes the merged stage 1 PR before resuming.
flux resume kustomization termix -n flux-system
flux reconcile kustomization termix -n flux-system
kubectl -n termix rollout status deployment/termix --timeout=16m
kubectl -n termix get pods -l app=termix
kubectl -n termix top pods
kubectl -n termix exec deploy/termix -- df -h /app/data
```

The startup probe allows up to ten minutes for database initialization; it
uses the upstream `/health` endpoint instead of the frontend landing page.
The memory limit is 2 GiB and CPU limit 1 core, providing headroom for plugin
migration and startup.

Acceptance gates:

- Flux and the Deployment are ready, with the expected 2.9.1 image.
- All existing users sign in to 2.9.1 at least once; verify Authentik sign-in
  returns the existing account, not a duplicate.
- Verify saved hosts, encrypted credentials and a real SSH connection, plus
  each user's TOTP or other stored plugin data if used.
- Check pod restarts, storage headroom and memory usage. If remote desktop
  is used, note that 2.9.1 upstream Compose uses a guacd companion; remote
  desktop is outside the existing SSH-only deployment scope.
- Before stage 2, take a second verified quiesced backup as above, and restore
  the replica count when finished. Do not merge a latest-version image change
  until these gates pass.

### Stage 2

Only make the final-version PR ready after confirming all stage 1 gates,
including every user's sign-in and the second quiesced backup. If the bridge
has not been deployed and accepted, stop. A backup from before stage 1 is
not a substitute for the post-migration backup.

The version-pinned standard image includes SSH and SSO plugins. It keeps
`PORT=3000`, the existing Service, PVC, legacy Authentik callback and
ExternalSecret settings. The upstream image launches as root to prepare
`/app/data` and then isolates plugin users; the container drops the default
capabilities and adds only the six documented by upstream
([Docker setup](https://docs.termix.site/install/server/docker/)).
The root filesystem remains writable for the vendor entrypoint; this is
an intentional compatibility exception, not privileged execution.
No NET_ADMIN is granted. The LAN-only changes below replace the previous
unrestricted SSH allowance and enable standard VNC.

After merging the final-version PR and verifying that Flux has fetched
the merged revision:

```bash
flux reconcile kustomization termix -n flux-system --with-source
kubectl -n termix rollout status deployment/termix --timeout=16m
kubectl -n termix get deployment termix -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n termix get pods -l app=termix
kubectl -n termix top pods
kubectl -n termix exec deploy/termix -- df -h /app/data
kubectl -n termix port-forward svc/termix 13000:3000
```

With the port-forward running, check both upstream backend health endpoints
in another management shell:

```bash
curl -fsS http://127.0.0.1:13000/health/live
curl -fsS http://127.0.0.1:13000/health/ready
```

Confirm OIDC returns to the same existing accounts and verify saved hosts,
credentials and SSH connections. The health checks are not a substitute
for these functional checks. Check the Plugins page for incompatible
plugins, upgrade separately installed plugins only after core is upgraded,
and review any new capabilities. The standard image works offline;
downloading additional plugins may require a separate reviewed egress policy.
Monitor plugin memory and storage consumption. The existing 500 MiB PVC is
retained; verify available filesystem space before deployment because plugin
migration and bundled files increase storage use. Expand in place if needed.

## Direct egress policy

The dedicated namespace retains its existing DNS, same-namespace and Kong
OIDC rules. The previous SSH wildcard egress is replaced in place. Direct
public IPv4/IPv6 egress has no allowance; the Calico default-deny remains
the enforcement boundary for other traffic.

| Destination | TCP ports | Purpose |
| --- | --- | --- |
| RFC1918 private LANs, excluding cluster Pod and Service CIDRs | 22, 8022 | SSH |
| Same private LAN scope | 5900 | Standard VNC |
| Debian Bookworm virt-launcher in the vms namespace | 22 | SSH via internal Service and MetalLB VIP |
| Kong namespace | 8000, 8443 | Authentik OIDC via existing ingress |
| kube-system namespace | 53 TCP/UDP | Existing DNS |

This allows the three RFC1918 ranges, not just a single VLAN: narrow them
to approved management CIDRs or individual hosts in a later change if
appropriate. The cluster Pod and Service CIDRs are excluded from the LAN
rules to avoid adding broad cross-namespace SSH/VNC access. A separate
selector-based rule permits only TCP/22 to the Debian Bookworm virt-launcher
pod in the vms namespace, whose ingress policy already allows Termix. Both
its ClusterIP and MetalLB LoadBalancer address translate to that pod on
Calico's iptables dataplane; the LAN CIDR rule alone does not permit the
translated destination. Other Kubernetes SSH destinations remain denied
unless explicitly allowed. Actual connectivity also depends on routing, downstream firewalls and listening services. A
private-only policy does not stop DNS recursion or traffic relayed by an
allowed internal SSH host or gateway. Enforce those constraints at the
resolver, gateway and destination hosts if required. The node's container
image pull is separate from application pod egress.

### Offline operation

- `ENABLE_TELEMETRY=false` locks anonymous usage statistics off.
- In Settings > Alerts (admin), turn off **Termix announcements**; this
  disables the announcement fetch while retaining local alerts.
- In Settings > Appearance, turn on **Disable Update Checks** for each
  user. This is a per-user setting; the server's scheduled check is
  disabled only when every user opts out.
- In Plugins > Updates, disable auto-update/pin approved plugin versions.
  Keep Community and custom registries disabled unless explicitly needed.
  The official registry cannot be disabled in the current release; registry
  and trust-refresh attempts may still be logged even with update notices
  disabled. Do not add a blanket HTTPS allowance to silence these warnings.
- The pinned standard image includes common plugins. Review upstream releases
  and apply server updates through GitOps; use signed offline plugin packages
  only when necessary. Blocking outbound trust refresh also means reviewing
  security advisories and plugin revocations through the maintenance workflow.

References: [updating](https://docs.termix.site/install/updating/),
[Alerts settings](https://docs.termix.site/plugins/alerts/reference/),
[usage statistics](https://docs.termix.site/plugins/telemetry/reference/),
[offline plugin installation](https://docs.termix.site/guide/plugins/).

## VNC and Intel vPro

`REMOTE_DESKTOP_ENGINE=builtin` selects the native engine in the bundled
Remote Desktop plugin; no external guacd service or port 4822 is needed.
Enable Remote Desktop in Settings and remove any saved per-host guacd
proxy override. Standard VNC on TCP/5900 is now allowed to private LAN
targets. Do not expose port 5900 to the internet.

The current Termix Remote Desktop plugin supports Intel AMT only via the
legacy standard VNC service on 5900. It is not an Intel RFB 4.0/TLS
redirection client. Modern AMT firmware has removed 5900 support; the
existing secure fleet configuration uses AMT TLS management (16993) and
TLS redirection (16995). Do not enable legacy unencrypted VNC, weaken
certificate handling or open AMT ports to Termix merely to work around this
limitation. Continue using the existing authenticated Intel management
console for AMT KVM and SOL, as documented in
[the vPro runbook](../../../docs/lifecycle/vpro-amt.md).
The separate Out-of-band plugin supports AMT power actions, not AMT KVM.

References:
[Remote Desktop plugin v1.4.5 Intel AMT setup](https://github.com/Termix-SSH/Plugin-Remote-Desktop/blob/v1.4.5/docs/index.md#intel-amt),
[Intel KVM developer guide](https://www.intel.com/content/www/us/en/docs/active-management-technology/developer-guide/2021/kvm.html),
[Intel port 5900 support note](https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/kvmapplicationdevelopersguide.htm).

## Connectivity validation

Run the Termix-specific network policy checks from a management shell:

```bash
./scripts/zero-trust-validate.sh --namespace termix
```

The full test includes the Debian VM SSH Service DNS name and the MetalLB
IP(s) discovered from its LoadBalancer status; the VM must be running and
listening on TCP/22. No VIP is hardcoded. For additional positive tests,
supply actual trusted LAN hostnames interactively or via private environment
values:

```bash
read -r -p "SSH TCP/22 target (blank to skip): " TERMIX_SSH_TARGET
read -r -p "SSH TCP/8022 target (blank to skip): " TERMIX_SSH_8022_TARGET
read -r -p "Standard VNC TCP/5900 target (blank to skip): " TERMIX_VNC_TARGET
export TERMIX_SSH_TARGET TERMIX_SSH_8022_TARGET TERMIX_VNC_TARGET
./scripts/zero-trust-validate.sh --namespace termix
unset TERMIX_SSH_TARGET TERMIX_SSH_8022_TARGET TERMIX_VNC_TARGET
```

To test directly from the actual application pod, use the bundled Node
runtime. This checks only TCP reachability to a specific approved endpoint,
not SSH authentication, the VNC protocol or TLS validation:

```bash
termix_tcp() {
  kubectl -n termix exec deployment/termix -- node -e '
    const [host, rawPort] = process.argv.slice(1);
    const port = Number(rawPort);
    const s = require("node:net").createConnection({host, port});
    s.setTimeout(4000);
    s.once("connect", () => { console.log("TCP reachable"); s.destroy(); });
    s.once("timeout", () => { console.error("TCP timeout"); s.destroy(); process.exitCode = 1; });
    s.once("error", e => { console.error(e.code || e.message); process.exitCode = 1; });
  ' -- "$1" "$2"
}
termix_tcp debian-bookworm-ssh.vms.svc.cluster.local 22
kubectl -n vms get svc debian-bookworm-ssh
VM_VIPS=$(kubectl -n vms get svc debian-bookworm-ssh \
  -o jsonpath='{.status.loadBalancer.ingress[*].ip}')
for vip in $VM_VIPS; do termix_tcp "$vip" 22; done

read -r -p "Approved internal SSH host: " SSH_HOST
termix_tcp "$SSH_HOST" 22
termix_tcp "$SSH_HOST" 8022
termix_tcp 1.1.1.1 443  # expected to fail
termix_tcp 140.82.121.4 22  # expected to fail
```

Also verify application login, existing SSH hosts, standard VNC where a
supported endpoint is listening, and check that OIDC remains functional.
Never treat a negative TCP test alone as proof of policy enforcement if
the target is not known to be listening or the test pod did not start.

## Human SSH certificate signing

The optional [human SSH pilot runbook](../../../docs/lifecycle/termix-human-ssh.md)
defines a separate Vault CA, short-lived certificates and a dedicated
Authentik authorization flow requiring TOTP **and** an approved YubiKey
WebAuthn credential. It uses a manually approved privileged Terraform root
and a one-host Debian Ansible rollout. Existing Termix OIDC, the automation
CA and direct internet-denial policies remain unchanged.

## Rollback

A Git revert or changing the image tag alone is **not** a data rollback after
a schema migration. Suspend Flux, stop Termix, restore the complete verified
backup made before the failed stage (including its keys and database), and
restore that stage's prior image in Git before resuming Flux. Retain the
expanded PVC size in Git; Kubernetes cannot shrink it. Verify the restored
volume and login before reopening the service.
