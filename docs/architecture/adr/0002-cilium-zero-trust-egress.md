# ADR 0002 — Cilium and workload-scoped Zero Trust egress

Status: **Proposed; production NO-GO pending evidence**  
Tracking: #565, #566, #567, #568; production implementation is #569.

## Context and repository baseline

Reviewed main at `2fbfacbb789d455b792d4d9a93e95870d167d2a2` (repository desired state, not a live audit).

| Evidence | Implication |
| --- | --- |
| [Calico Installation](../../../platform/networking/calico/k8s/installation.yaml), [Wave 2](../../lifecycle/wave2-calico.md) | Calico 3.32.1, Tigera operator, iptables, BGP enabled, VXLAN cross-subnet, Calico IPAM, 10.244.0.0/16 Pod pool, /26 allocation, host ports, and first-found addresses. Do not equate this with a plain VXLAN-only installation. |
| [Calico Flux](../../../compute/eliteboxes/platform/calico-kustomization.yaml) and [CRDs](../../../compute/eliteboxes/platform/calico-crds-kustomization.yaml) | Separate owners, prune=false, calico depends on CRDs. Keep both inventories and operator installation until an approved retirement step; suspend bootstrap reconciliation only in a dedicated change window. |
| [Global policy](../../../platform/networking/network-policies/global/00-default-deny.yaml), [policy conventions](../../../platform/networking/network-policies/network-policies.md) | Ordered Calico GlobalNetworkPolicy covers non-system namespaces; Kubernetes NetworkPolicies are co-located. The GlobalNetworkPolicy is not a portable Kubernetes policy and cannot be dropped. Existing exclusions are a minimum compatibility baseline, not a reason to expand trust. |
| [Felix settings](../../../platform/networking/calico/k8s/felixconfiguration.yaml) | Explicit workload-to-host allowance was needed for Kubernetes API Service DNAT. Test real Service and direct API paths under Cilium before adoption. |
| [Flux source](../../../compute/eliteboxes/flux-system/gotk-sync.yaml), [Flux egress](../../../platform/networking/network-policies/flux-system-netpol.yaml) | Root reconciliation uses Git over SSH. Existing internet TCP/22 and TCP/443 allow applies to all Flux pods. L7 HTTPS cannot inspect SSH. Broad overlapping L4 allowances would defeat L7 authorization; do not enable a CNP and assume it overrides them. |
| [Semaphore policy](../../../infra/semaphoreui/semaphoreui-netpol.yaml), [Termix policy](../../../workloads/apps/termix/termix-netpol.yaml) | Semaphore has Git/Ansible broad external access and separate management SSH. Termix has scoped private LAN SSH/VNC and gateway access. Preserve these distinct flows; never give Termix GitHub access just for convenience. |
| [CoreDNS](../../../platform/networking/coredns/coredns-configmap.yaml), [MetalLB](../../../platform/networking/metallb/README.md) | Preserve custom forwarding and split-horizon resolution, L2 service advertisement and client-source semantics. Do not enable Cilium BGP/L2 announcements or kube-proxy replacement in the same migration. |
| [Readiness checks](../../../automation/ansible/roles/maintenance_readiness/tasks/calico.yml), [kubeadm repair baseline](../../../automation/ansible/roles/wave3_kubeadm_config_repair/defaults/main.yml) | Current maintenance gate is Calico-specific; target Kubernetes version in repair config is 1.35.0, not proof of actual version. Replace readiness checks only after dual coverage and acceptance. |

Other dependencies to test: Longhorn, KubeVirt/CDI (including VM data path and network attachments), Kong, Authentik/OIDC, DNS (Pi-hole/Unbound), Vault/ESO and cert-manager, cloudflared and monitoring. Host networking, node image pulls and external runner traffic are outside pod L7 enforcement; retain network firewall/end-point controls.

## Decision

Adopt Cilium as a proposed **primary CNI** (not chaining), with cluster-pool IPAM, tunnel routing, kube-proxy retained, node-local Envoy L7 proxy, Hubble relay and Prometheus metrics. Initially retain existing L2 load balancing, host routing/netfilter behavior, service CIDR, DNS and OIDC. Choose production Pod CIDR only after route/IPAM inventory; no overlapping pools. Cilium 1.20.6 is a pinned rehearsal candidate, whose documented Kubernetes support includes 1.33–1.36; verify current patch/advisories, chart provenance and actual kernel requirements before production promotion.

```mermaid
flowchart LR
  A[Workload identity / ServiceAccount] --> B[Cilium eBPF L3/L4 and DNS]
  B --> C[Node-local Envoy selective TLS and HTTP]
  C --> D[Approved SaaS resource and operation]
  B --> E[Default deny]
  C --> E
  B --> F[Hubble metrics and verdicts]
  C --> F
  F --> G[Prometheus / Grafana]
```

- Port existing Calico global baseline to **explicit namespace Kubernetes ingress/egress default-deny policies** generated from an approved inventory (include new namespace onboarding/admission guard). Keep existing per-component KNPs and test semantics, especially ipBlock/DNAT. Add CiliumClusterwideNetworkPolicy only where necessary and validated. Never select infrastructure indiscriminately or remove default-deny during production service.
- Deploy Cilium and CRDs through dedicated Flux reconciliation under `platform/networking/cilium/` and `compute/eliteboxes/platform/` in a future separately approved PR. Bootstrap the CNI out-of-band from reviewed, pinned local chart if needed; adopt without recreating underlying resources. Keep CRD and generated secret prerequisites separate from consumers with readiness gates.
- First allowlist specific workloads and DNS via trusted CoreDNS. Restrict HTTP host, normalized path and method by workload ServiceAccount, plus verified upstream TLS; disclose and review the private CA blast radius. Pilot without authenticating to GitHub. Lab only uses public test repositories and a short-lived CA; production CA design uses dedicated limited-scope issuer, ESO/Vault or cert-manager with separately approved trust/rotation/access controls. Never commit private keys.
- Use Hubble for network identity/verdicts, DNS and L7 visibility; export only approved metrics/access metadata with redaction, restricted access and retention. Keep credentials, request bodies and sensitive query strings out of logs. Establish baseline CPU/memory, DNS and request latency before enabling L7; alert on deny and proxy failures.

## Migration choice and security gate

The upstream live migration guide requires distinct pools and overlay ports, temporarily disables Cilium network policy enforcement and explicitly lists existing policy providers and BGP routing as untested. The current Calico config has both. **Do not execute that recipe against the production cluster.** Current recommended target is a parallel clean Cilium cluster (or separately approved isolated rebuild if hardware capacity prevents parallel operation), with migrated workloads/data, a tested recovery route and reversible ingress/DNS change. A rolling in-place migration is only reconsidered if a representative kubeadm rehearsal demonstrates supported routing and uninterrupted equivalent isolation, with independent compensating firewall controls and explicit approval. WSL single-node is not that evidence.

| Option | Assessment |
| --- | --- |
| Parallel clean cluster | Preferred security/rollback posture; extra capacity, storage/data migration, separate address pools, service cutover and recovery testing required. |
| Rebuild isolated cluster | Fallback if no parallel capacity; downtime and verified full recovery required; owner approval mandatory. |
| In-place rolling CNI migration | Blocked: unsupported/unvalidated BGP and policy-preservation assumptions; do not disable policies in production. |
| Calico chaining | Not selected: does not prove full primary-CNI migration and feature parity. |

## Resource-level authorization matrix (proposed)

| Client | Initial control | Later scope |
| --- | --- | --- |
| Flux source-controller | Preserve existing SSH until separately approved HTTPS migration | Scoped GitHub deploy identity, exact repo Git smart-HTTP read endpoints (GET info/refs, POST git-upload-pack), approved OCI/Helm endpoints |
| Other Flux controllers | DNS, API, same-namespace dependencies and metrics only after inventory | Remove unnecessary broad egress per component |
| Semaphore | Approved automation Git + Galaxy destinations and separate existing management SSH | Scoped repo operations and workload identities |
| Argo CD repo-server | Inventory actual repos/protocols | Specific repo and registry paths |
| Renovate | Inventory runner location and GitHub App permissions | Separate read/write operations and target repos; GraphQL body-aware policy where required |
| Termix, Vault, DNS workloads | No GitHub by default absent documented need | Explicit exception with expiry |

REST paths must be anchored at repository boundaries and only required operations allowed. GraphQL uses a single path (block or use a body-aware gateway), Git SSH incl. port 443 alternate transport, raw assets, redirects, DoH/QUIC, direct IP and shared-IP hostname validation require separate tests. FQDN rules learn IPs, not repository identity; TLS/HTTP host and upstream verification matter. Git readers can still send arbitrary request data; endpoint allowlists are not DLP. A compromised approved repo remains a risk; use scoped credentials, artifact verification, runtime detection and auditing.

## Acceptance

- Read-only live inventory and capacity/backup/recovery evidence reviewed; coordinate #549 before production. No unresolved P1/P2 policy or availability gaps.
- Isolated WSL MicroK8s lab demonstrates fresh baseline, Cilium takeover, L7 and rollback. Representative multi-node kubeadm lab proves target topology, Calico policy translation, service routing and storage.
- Independent production PR for #569; no live root changes or active manifests in this PR. No production go/no-go until owner approves architecture and both rehearsals.
- See [migration runbook](../../lifecycle/cilium-migration.md) and [rehearsal](../../../platform/networking/cilium/rehearsal/README.md).

## References

- https://docs.cilium.io/en/stable/installation/k8s-install-migration/
- https://docs.cilium.io/en/stable/network/kubernetes/compatibility/
- https://docs.cilium.io/en/stable/network/kubernetes/requirements/
- https://docs.cilium.io/en/stable/helm-reference/
- https://docs.cilium.io/en/stable/security/tls-visibility/
- https://docs.cilium.io/en/stable/security/policy/
- https://docs.github.com/en/graphql/guides/forming-calls-with-graphql
