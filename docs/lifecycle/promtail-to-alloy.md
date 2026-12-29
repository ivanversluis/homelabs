# Promtail to Grafana Alloy migration

Promtail reached end of life on 2026-03-02. Alloy v1.23.0 is pinned; see [release](https://github.com/grafana/alloy/releases/tag/v1.23.0) and [migration guide](https://grafana.com/docs/alloy/latest/set-up/migrate/from-promtail/).

This PR prepares both collectors under the existing observability Flux owner. No namespace, Loki storage, Grafana datasource, or public routes change. The Alloy DaemonSet remains unscheduled until the operator explicitly labels a node; Promtail schedules only on nodes not labeled alloy. This is a staged maintenance switch, not a second GitOps owner.

## Before merging

- Verify CI validates the pinned Alloy configuration and rendered manifests. Verify the pinned image is pullable.
- Verify node disk headroom and existing Loki ingestion; capture representative LogQL results (namespace, instance, container, app, component, level, job) privately.
- Ensure no node already has homelab.io/log-collector=alloy.
- Review hostPath permissions: CRI logs are read-only; the dedicated root-owned node data directory stores positions across pod restarts. No privileged mode, extra capabilities, Docker mounts, or external egress. Existing namespace DNS/Loki policy and explicit API policy apply.

## Cutover after merge

From an independent management session:

```bash
flux reconcile kustomization observability -n flux-system --with-source
kubectl -n observability get daemonset promtail alloy
kubectl get nodes -L homelab.io/log-collector
```

Alloy desired count initially zero. Select one worker by name:

```bash
NODE='<selected-node>'
kubectl label node "$NODE" homelab.io/log-collector=alloy --overwrite
kubectl -n observability get pods -l app.kubernetes.io/component=log-collector -o wide
```

Wait until Promtail has stopped on that node and Alloy is Ready. DaemonSet controllers reconcile independently: a brief gap/overlap is possible. Existing Promtail offsets are ephemeral, so first-start Alloy intentionally replays retained files; duplicate/rejected old entries are possible and no zero-loss claim is made. Verify fresh logs and labels in Loki, including CRI timestamps and Firewall Manager level parsing, check Alloy component health and logs, memory and disk usage. Verify network tests via scripts/zero-trust-validate.sh --help and select observability. Repeat one node at a time, including the control plane, only after acceptance.

Rollback a node if Alloy does not deliver:
```bash
kubectl label node "$NODE" homelab.io/log-collector-
```
Wait for Promtail readiness and fresh Loki data. Keep Alloy position files; do not erase them or Loki data. A reverted collector can replay retained logs.

After all nodes have been accepted, record the result privately and submit a small GitOps cleanup PR to remove Promtail resources and API allowance and remove the temporary node selector (so Alloy also schedules on future nodes). Do not remove Promtail prematurely or leave the temporary label as the permanent scheduling contract. No unsupported software should remain running after the cutover.
