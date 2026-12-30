# Homelab service availability standard

Status: proposed | Owner: Homelab maintainers | Tracking: #543

## Purpose

Healthy endpoint routing, immutable workloads and actual failover are separate concerns. GitOps preserves desired state; it does not make an application highly available by itself. A workload can be correctly removed from traffic and still leave a service unavailable if there is no replacement backend.

## Availability classes

Select a class during onboarding and record it in the service documentation or an ADR. Do not infer HA solely from a replica count.

| Class | Intent | Required design |
| --- | --- | --- |
| Single instance | Small/non-critical application; downtime accepted | One replica allowed. Declare expected recovery, persistence/backup needs, and an appropriate readiness check for client-serving workloads. |
| Recoverable | Important stateful or operational workload; brief interruption accepted | Document restart/rescheduling, storage recovery, dependencies, monitoring and recovery procedure. Redundant storage is not redundant application state. |
| Redundant (HA) | Service must tolerate at least one explicitly defined member or node failure | At least two independently ready serving instances where supported, explicit failure-domain placement, health-aware routing, safe disruption/upgrade policy, dependency failover and tested recovery. Quorum services require an odd voting topology where appropriate and product-specific quorum validation. |

A small application does not need multiple replicas or a PDB by default. Choose HA only where availability requirements justify resource use and operational complexity.

## Controls

| ID | Control | Applies |
| --- | --- | --- |
| HA-01 | Client-facing Kubernetes Services respect readiness. Audit rendered Helm resources for `publishNotReadyAddresses`; permit peer-discovery exceptions only by name, purpose and documented client isolation. | All client Services |
| HA-02 | Readiness proves the instance can serve the intended protocol. For DNS, query the local resolver and validate response code plus an expected answer; for HTTP use application readiness endpoints; for databases use vendor-supported checks. TCP-only is not sufficient proof of application function. | Client-facing workloads |
| HA-03 | Separate startup, readiness and liveness. Bound timeouts and thresholds; do not make liveness fail solely because a shared upstream is unavailable. Avoid cascading restarts. | All long-running services |
| HA-04 | Select replicas based on required failure tolerance and product architecture. Validate quorum and workload state; never scale a single-writer datastore by simply increasing replicas. | HA |
| HA-05 | Spread replicas across distinct `kubernetes.io/hostname` failure domains; restrict control-plane placement for ordinary workloads. Account for physical hypervisor/storage/network common dependencies. | HA |
| HA-06 | Use stable Service endpoints and selectors for application traffic; review static EndpointSlices, external upstreams, node addresses, client retries and DNS TTL/cache/connection persistence. | All client Services |
| HA-07 | Configure disruption budgets and a safe update strategy with sufficient surge capacity; PDBs cover voluntary evictions, not hard failures. Keep stateful upgrades supervised when necessary. | HA |
| HA-08 | Monitor both each member's readiness and end-to-end availability; use bounded synthetic probes that measure actual function. A successful aggregate check cannot show all members are healthy. | Recoverable/HA |
| HA-09 | Test loss of one member, then one node, and recovery in a safe order. Record recovery time, traffic behavior and rollback. Never intentionally reduce a degraded quorum. | HA |
| HA-10 | Document storage ownership, application-level replication, recovery point/time objectives, dependencies, recovery runbook and exception owner. | Recoverable/HA |

## Health-aware routing and failure boundaries

- Kubernetes readiness and EndpointSlices govern new eligible Service traffic; existing connections and DNS caching may persist. Node health detection and dataplane updates are asynchronous.
- Prefer protocol-level local checks over dependency-wide tests; use separate synthetic tests for uncached upstream application availability. A shared upstream outage can make all members unable to serve; define whether to fail closed, serve cached data or degrade, and monitor it.
- A healthy control plane is necessary for ongoing reconciliation of endpoint state. Plan redundant control-plane quorum and a stable API endpoint separately from application replicas.
- An HA service is not accepted until the relevant failure scenario is tested. For MetalLB L2, verify advertisement movement, client ARP convergence and local endpoint availability; for Kong, verify each gateway's config and readiness. For external endpoints, choose suitable active health checks rather than assuming static addresses are monitored.
- Preserve default-deny policies and GitOps ownership. Never expose a private domain or secret, and never bypass authentication or security controls for health checks.

## Implementation and evidence

Start with report-only `scripts/lifecycle/validate-service-availability.py`. The maintained inventory below is explicit and can grow as services are classified. Raw YAML inspection is not equivalent to Helm/Kustomize rendering or live verification; chart-specific tests and runtime acceptance are separate gates.

- [Availability inventory](service-availability-inventory.yaml)
- [Onboarding ADR](adr/0001-service-availability-at-onboarding.md)
- [Kubernetes readiness documentation](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/)
- [EndpointSlices](https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/)

Record each HA service's targeted scope (member loss, node loss, or independent failure-domain loss), recovery targets, observation window and rollback before changing production. Initial targets such as 15 seconds for local member exclusion and 60 seconds for node failover are design objectives, not guarantees; tune from measured data, including retries, propagation and caching.

Existing gaps are tracked under #543. Do not make single-replica workloads noncompliant simply because they are small or intentionally non-HA. Future blocking rules require explicit owner approval, chart rendering and a reviewed exception mechanism.
