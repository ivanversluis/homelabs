# HashiCorp Vault — homelab service

## Sources

- [HashiCorp Vault documentation](https://developer.hashicorp.com/vault/docs)
- [HashiCorp Vault chart](https://artifacthub.io/packages/helm/hashicorp/vault)
- [Issue #256 — deterministic Vault recovery](https://github.com/ivanversluis/homelabs/issues/256)
- [Production migration design and gates](../../docs/lifecycle/vault-raft-migration.md)
- [Comprehensive 2026-10-19 rehearsal report / overnight handover](../../docs/lifecycle/vault-raft-migration-rehearsal-2026-10-19.md)
- [Synthetic step-by-step rehearsal](./candidates/raft-ha/rehearsal/README.md)

## Objective

Provide centralized secrets and short-lived SSH signing for applications, External Secrets Operator (ESO) and the Semaphore/Ansible control tower. Vault is foundational infrastructure, so independent break-glass access and backups must work when Vault is sealed or unreachable.

## Production desired state

- **GitOps:** `infra/vault/helmrelease.yaml`, reconciled by Flux. Do not reconcile this configuration against unmigrated file storage; complete the supervised [production cutover](../../docs/lifecycle/vault-production-cutover.md) first.
- **Namespace:** `vault`; chart **0.34.1**, server image **hashicorp/vault:2.0.4**.
- **Mode:** three integrated Raft voters, one active leader, two standby members; majority of two required.
- **Storage:** dedicated 10Gi RWO `longhorn-worker` claims; retain on scale-down and StatefulSet deletion. Preserve the original retained file-backend PV, scratch claim and backups throughout the rollback interval.
- **Placement:** hard worker and pod anti-affinity, PDB maxUnavailable=1, OnDelete update strategy. Never deliberately disrupt two voters.
- **Networking:** original ClusterIP and UI Service contracts, API TCP 8200, Raft TCP 8201, telemetry retention 12h. Production Kubernetes auth delegation stays enabled.
- **Seal:** manual Shamir after restart; no auto-unseal is configured. A sealed pod remains live but is excluded from ready service endpoints.
- **Probes:** bounded 111-second liveness startup delay, ongoing liveness checks, strict readiness. This setting alone does not establish a recovery-time guarantee.
- **Flux:** preserve release history, no automatic failure remediation, normal Helm wait after maintenance.

The candidate under `candidates/raft-ha/` is intentionally excluded from GitOps
and retains the rehearsal baseline. The migration guide and historical
rehearsal report are preparation records, not current live-status reports.

## Recovery and validation

Use the [migration guide](../../docs/lifecycle/vault-raft-migration.md) and
[production cutover checklist](../../docs/lifecycle/vault-production-cutover.md).
Before resuming the owning Flux Kustomization, verify its source revision
contains the activation change, compare the exact desired values locally,
confirm three healthy voters and independent verified backups, and validate
ESO and SSH signing. Do not rerun migration on initialized Raft storage.

Scheduled independently accessible Raft backups, retention, recovery drills,
key custody and recovery objectives require ongoing operator ownership; do
not infer a 24h RPO from a one-off snapshot.

## Operator safety

Never initialize Vault just because its pod is unready. Distinguish `Sealed=true` from `Initialized=false`; do not delete the old PVC/PV or run `vault operator migrate` over initialized Raft data. Keep Shamir shares/tokens and Vault backup contents outside Git, tickets, chat and command arguments. The legacy `scripts/vault-post-deploy.sh` is a bootstrap script and must not be used for the Raft cutover or failover recovery.

## Human authentication

See the [OIDC and group RBAC operator runbook](oidc/README.md) for the Kong route, existing Authentik deployment and controlled Vault role configuration (#474).
