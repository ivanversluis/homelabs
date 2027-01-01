# Cilium migration and recovery runbook — proposed

Issues #566–#569. Follow [ADR 0002](../architecture/adr/0002-cilium-zero-trust-egress.md). Do not apply production changes from this document. Only the isolated [WSL MicroK8s rehearsal](../../platform/networking/cilium/rehearsal/README.md) has executable change steps. Live inventory required before a target-specific production runbook can be frozen.

## 1. Production preflight (read-only)

Run from an authorized administration workstation against an explicitly set, verified homelab context; keep outputs private and redact before publishing. Do not use the MicroK8s lab context here.

```bash
read -r -p 'Verified homelab kubectl context: ' CTX
test -n "$CTX" || exit 1
k() { kubectl --context "$CTX" "$@"; }
k cluster-info
k version
k get nodes -o wide
k get nodes -o custom-columns=NAME:.metadata.name,KERNEL:.status.nodeInfo.kernelVersion,RUNTIME:.status.nodeInfo.containerRuntimeVersion,PODCIDR:.spec.podCIDR
k -n kube-system get cm kubeadm-config kube-proxy
k -n kube-system get pods -o wide
k get installation.operator.tigera.io default -o yaml
k get tigerastatus
k get ippools.crd.projectcalico.org -o yaml
k get bgpconfigurations.crd.projectcalico.org -o yaml
k get bgppeers.crd.projectcalico.org -o yaml
k get globalnetworkpolicies.crd.projectcalico.org -o yaml
k get networkpolicies -A -o yaml
k get namespaces --show-labels
k get svc,endpointslices -A
k get pdb,pvc -A
k get pv,storageclass
k get pods -A -o wide
k -n flux-system get gitrepositories,kustomizations,helmreleases
k -n flux-system get kustomizations calico calico-crds -o yaml
k -n longhorn-system get volumes.longhorn.io
k -n metallb-system get ipaddresspools,l2advertisements
k get events -A --sort-by=.lastTimestamp
```

On each target node, using independent console access or approved Semaphore read-only inventory:

```bash
uname -r
ip -br addr
ip route show table all
ip -d link show
sudo ls -la /etc/cni/net.d /opt/cni/bin
sudo ls -la /sys/fs/bpf
findmnt -t bpf,cgroup2
sudo iptables-save
sudo nft list ruleset
sudo crictl info
# If installed: verify kernel capabilities locally, not against a URL.
sudo bpftool feature probe kernel
```

Record actual versions, topology, BGP neighbors/routes, encapsulation ports, MTU, kube-proxy mode, service/pod/LAN/VPN overlap, DNS paths, IPv6 status, node hostPorts, capacity, PDB/drain constraints, policy owners and host endpoints. Check supported Cilium kernel/config and Kubernetes version against pinned release documentation. Reuse existing maintenance readiness playbook, including Calico/Longhorn checks. Unknown or degraded critical dependencies = no-go. Do not paste private outputs to GitHub.

## 2. Backups and recovery prerequisites

- Verify independent KVM/console on every intended node, management/API connectivity outside pod network and local admin kubeconfig. Confirm #549 or equivalent accepted control-plane recovery and available capacity.
- Create tested encrypted backups of etcd (use existing supported kubeadm/etcd procedure and verify snapshot with matching etcd utility), control-plane manifests/PKI, node CNI config/binaries, current routing/firewall state, Flux Git revision/owners and current Calico CRs; do not publish secrets. Keep copies off-cluster. A snapshot is not a storage backup.
- Verify application-consistent Longhorn/PVC and database backups, restore onto independent test storage; verify Vault unseal/recovery is available. Quorum state and RPO must be explicit. No two writable instances against the same underlying volume.
- Document target RTO/RPO per service, capacity for separate cluster, maintenance window, responsible operator, rollback trigger and check-point. Validate backup restore in representative kubeadm environment before any live cutover.

## 3. Approved target path (future #569)

1. Build separate target cluster with locked Kubernetes/OS/chart versions and non-overlapping node/pod/service networks while old cluster continues serving. If no capacity, stop and seek approval for isolated rebuild with tested restore. No production live dual-CNI recipe.
2. Install reviewed official local Cilium Helm chart with kube-proxy retained, BGP/L2 announcements disabled, explicit routing/IPAM and node CNI paths. Download locally, verify provenance where available, review rendered manifests and image digests, obtain approval; no remote apply. Establish health and baseline metrics. Do not bootstrap from Flux until pod networking/API are functional.
3. Translate global default-deny to namespace policies before admitting application pods; keep equivalent isolation and namespace onboarding gate throughout. Review each old policy using explicit selectors and ipBlock/DNAT behavior. Preserve system exclusions initially; review separately. Do not assume Calico GlobalNetworkPolicy has effect on Cilium.
4. Adopt Cilium into a dedicated Flux HelmRelease/Kustomization with stable ownership and explicit dependsOn ordering. Root remains unchanged until an independently reviewed activation PR. Keep CRDs/prune protection, no accidental namespace or storage recreation. Use separate reconciliation boundary for TLS secret creation/readiness before CNP consumer. Freeze/adopt only with operator approval.
5. Restore/migrate applications and secrets in dependency order: storage, DNS/API, cert-manager/Vault/ESO, GitOps, gateway and identity, monitoring, workloads. Verify actual service response from pod and LAN, cross-node traffic, DNS/OIDC and VM connectivity. Data writes stay on one authoritative cluster. Do not switch production DNS or MetalLB VIPs until ready; avoid dual advertisements.
6. Canary selected non-critical GitHub REST clients: no broad allow that bypasses CNP. Pilot TLS certificates are only for specific destinations and trusted only by opted-in workloads. Verify allow and deny flows plus trust/rotation failure. Then separately migrate Flux SSH to HTTPS with a scoped credential and verify reconciliation using staged source; keep independent bootstrap/revert path. No untested disruption to Flux.
7. Approved traffic/data cutover; retain old cluster isolated and recoverable. Validate before expansion, measure capacity and alerting. Keep Calico recovery artifacts until owner accepts. Retire only in a separate reviewed cleanup PR; respect Flux prune=false and owner transfer rules.
8. Update readiness automation to cover Cilium before retiring Calico checks; lifecycle/version pinning, Hubble dashboards, exception inventory and operations ownership.

## 4. Stop / rollback

Stop on an unhealthy node/API or DNS, failed Flux reconciliation, lost default-deny or unexpected permit, any persistent-data loss/quorum degradation, failed ingress/VM/LAN check, certificate rejection, proxy fail-open, or significant performance regression. Set explicit measured thresholds before change (proposed lab targets: no new critical alerts, no failed functional checks, p95 latency within 20% of baseline with comparable load, no sustained resource saturation). Single failure in denied operation tests is a blocker.

- **Parallel cluster:** stop onboarding, isolate target, preserve logs privately; revert approved traffic cutover to old cluster only after confirming old data is authoritative or application-consistent reverse restore/reconciliation is done. Never route clients to stale data blindly. Restore old DNS/VIP only once target no longer advertises it; validate old Calico/default deny/API/Flux/storage.
- **Isolated rebuild:** stop and invoke tested recovery procedure from encrypted etcd/node and workload backups. Recover with matching original versions, restore Calico CNI and operator/CRDs/Flux owners from original pinned Git revision, restore data independently and validate. No ad hoc deletion of CNI CRDs, interface flushing, or generic `kubectl delete -f` in production.
- In-place rollback cannot be frozen until representative routing and security rehearsal succeeds; no speculative node commands for that path.
- Record timestamps, decision and RTO/RPO achieved. Verify functional checks below after restoration. Resume Flux only after safe ownership/inventory and source path verified.

## 5. Acceptance checklist

| Test | Expected |
| --- | --- |
| Kubernetes API / Ready / Flux | API via Service and management endpoint, all nodes ready, source and all critical Kustomizations ready, no unexpected prune or stuck webhook |
| DNS | Pod real A/AAAA where configured, internal Service, split-horizon gateway; upstream failover as designed; no unapproved resolver or DNS tunneling path |
| Dataplane and policies | Cross-node pod/service, expected allowed and denied ingress/egress across namespaces, default-deny for new namespaces; hostNetwork boundaries documented |
| MetalLB and Kong | LAN/tunnel access, L2 announce/withdraw, health-aware backends, source IP, OIDC callbacks |
| Stateful | Longhorn healthy, PVC read/write with safe test volume, database/Vault health and secret delivery; VM and SSH access |
| GitHub | Authorized repo/method, denied other repo/method, untrusted workload and alternate path, verify HTTP verdict (not just network failure), read-only Git fetch |
| Observability | Hubble identity and verdicts; restricted logs redacted; alerts and resource baselines |
| Recovery | Tested rollback with functional checks repeated and recorded RTO/RPO; no production guarantee from single-node WSL |

Record evidence privately; only sanitized pass/fail, timestamps and conclusions in issues. Stage 4 requires owner approval and a closer kubeadm rehearsal; WSL validates functionality, not production migration safety.
