# ADR 0001 — Select service availability at onboarding

- Status: Proposed
- Date: 2026-12-30
- Tracking: #543, #547
- Decision scope: New services and changes to existing service availability classes

## Context

Kubernetes Deployments, StatefulSets and Services provide orchestration primitives, but replicas are not a guarantee of application availability. Readiness can be bypassed by Service flags or can test only a listening port. Co-located replicas, single-writer state, unavailable upstreams or a failed control plane can prevent failover. Conversely, requiring multiple replicas for every small application wastes memory, introduces storage complexity and can create incorrect distributed-state assumptions.

## Decision

Select one of three availability classes — single instance, recoverable, or redundant (HA) — before implementation. Apply the [availability standard](../availability-standard.md). For an HA designation, explicitly design the number of serving replicas, placement across independent failure domains, readiness/liveness/startup behavior, dependency and data topology, stable client routing, disruption/update strategy and end-to-end monitoring. A service is not considered proven HA until the agreed failure scenarios have passed.

For a deliberately single-instance application, one replica is acceptable. Document downtime tolerance and recovery; still provide appropriate readiness for client traffic and protect persistent data. No mandatory PDB or duplicate replica is required solely for onboarding.

## Alternatives considered

- Require two replicas for all workloads: rejected; storage/application semantics differ and small workloads do not justify blanket cost.
- Rely on Kubernetes defaults: rejected; chart defaults and shallow probes can route to non-functional or sealed members.
- Make all HA decisions at incident time: rejected; availability requirements should be explicit before deployment.

## Onboarding record

Copy this checklist to the service design or onboarding PR.

- Service name / owner:
- Availability class: Single instance | Recoverable | Redundant (HA)
- Failure scope and tolerated outage / RTO / RPO:
- Client endpoint(s), protocol and selector/health gating:
- Startup, readiness and liveness checks; local functional test:
- Instances and placement; data/quorum/failure-domain assumptions:
- Critical upstreams, routing/failover and common dependencies:
- Update/disruption strategy, surge or supervised sequencing:
- Persistent state, backup/restore and rollback:
- Synthetic and per-member monitoring:
- HA acceptance tests and measured recovery (or single-instance accepted downtime):
- Exceptions, reason, owner, review date:
- Review outcome:

## Consequences

The repository will report availability gaps; it will not automatically force application scaling. Changes to cluster quorum, stateful topology or external ingress require a separate reviewed plan. HA claims must be scoped and supported by runtime evidence, while GitOps retains the desired immutable configuration. Reviewers check this ADR for new services and availability class changes.
