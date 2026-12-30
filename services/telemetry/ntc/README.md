# Network Telemetry Collector worker (NTC #16)

This is the first ingestion stage: one Pi-hole v6 source, one collector and
ClickHouse HTTPS, no listener, external ingress, or new public routes.
The image is the approved multi-platform v0.1.0 release, pinned to the manifest
digest recorded by NTC's successful J5 GitOps handoff (workflow run 49109689512).
The image uses UID/GID 65532 and its `ntc` entrypoint.

## Before merging this worker rollout

1. Merge and apply the separate Terraform ESO policy change (the existing
   ClickHouse policy and the NTC policy), including the documented additive
   attachment of `eso-read-services-telemetry-ntc`. Do not replace the other
   policies on the ESO role.
2. Confirm `secret/registry/github` already contains `username` and `password`
   with package-read access to the private NTC image. ESO creates an image
   pull Secret for the two service accounts; neither container mounts the PAT.
3. Review Grafana datasource access (only authorised organization users),
   ClickHouse disk/Longhorn health and backup, and the 90-day schema TTL.
   The 1Gi ClickHouse volume is smoke-test capacity, not a 90-day sizing
   guarantee; the additional 1Gi RWO collector PVC uses `longhorn-worker`.
   Confirm free capacity for Longhorn replicas and snapshots. Stop ingestion
   before either volume becomes full; do not reduce durability to make room.
4. Choose the **existing trusted HTTPS Pi-hole endpoint** (port 443) tested by
   NTC, not a public tunnel or the plaintext cluster service. The endpoint must
   resolve to one private RFC1918 IPv4 address, with a matching TLS name and
   trusted CA. This PR intentionally does not modify the live Pi-hole DNS
   workload. For the Kubernetes Pi-hole currently exposing only HTTP, or
   multiple source IPs, first review a separate HTTPS/source-network change.
   Generate a dedicated Pi-hole app password (not the administrator password)
   and confirm the API supports query retrieval. Prepare the public CA bundle
   from the trusted source, not a certificate obtained from an unverified peer.

In a trusted Bash session with kubectl and jq, authenticate to the active Vault
pod using your authorized operator session. Input only locally; no private
addresses, credentials or CA private keys go into Git:

```bash
export ACTIVE=vault-0 # change to actual active member
kubectl -n vault exec -it "$ACTIVE" -c vault -- vault login -no-print
read -rp 'Pi-hole verified HTTPS URL: ' PIHOLE_ENDPOINT
read -rp 'Pi-hole private IPv4 /32: ' PIHOLE_CIDR
read -rp 'Path to trusted Pi-hole CA PEM: ' PIHOLE_CA
read -rsp 'Pi-hole app password: ' PIHOLE_APP_PASSWORD; echo
printf '%s' "$PIHOLE_APP_PASSWORD" | jq -Rs \
  --arg endpoint "$PIHOLE_ENDPOINT" --arg cidr "$PIHOLE_CIDR" \
  --rawfile ca "$PIHOLE_CA" \
  '{endpoint:$endpoint,cidr:$cidr,ca:$ca,app_password:.}' |
  kubectl -n vault exec -i "$ACTIVE" -c vault -- \
    vault kv put -mount=secret -cas=0 services/telemetry/ntc/pihole -
unset PIHOLE_APP_PASSWORD PIHOLE_ENDPOINT PIHOLE_CIDR PIHOLE_CA
```

CAS 0 prevents overwriting any earlier entry. For existing entries, use a
reviewed, version-checked rotation rather than deleting the secret. The source
address selector is synced separately (without credentials) into the Flux
namespace and must be an RFC1918 /32. It restricts worker HTTPS egress. DNS
egress is limited to kube-system port 53; upstream and ClickHouse TLS remain
verified. Keep the upstream URI and allowed IP consistent. For a changed
source identity, explicitly review the source generation and durable state;
do not reuse a watermark across unrelated sources.

## Rollout

Three Flux reconcilers gate ingestion:
- `ntc-bootstrap`: ESO projects the private registry configuration, separate
  migrator/writer passwords, public ClickHouse and Pi-hole CA, source config,
  and private egress selector.
- `ntc-migration`: waits for bootstrap and ClickHouse. Executes the released
  NTC image's checksum-validated additive migrations once under the
  migrator identity; never copies SQL into the homelab repository. The
  versioned Job remains so Flux can track completion. On failure diagnose
  first, then delete only the failed Job and reconcile to retry the same
  idempotent migrations. For a future release use a reviewed new Job name.
- `ntc-worker`: waits for successful migration and Longhorn. Preflight
  validates the configuration, verifies destination TLS/auth, tests writer
  INSERT grants and probes source TLS/auth without printing probe results.
  The worker has no migration credential. The updated ClickHouse template
  uses a new ESO Secret name, triggering a rollout and preventing mounting
  the old grants; the preflight also rejects a stale usage-only server.

```bash
flux reconcile kustomization flux-system -n flux-system --with-source
flux reconcile kustomization clickhouse-bootstrap -n flux-system --timeout=5m
flux reconcile kustomization clickhouse -n flux-system --timeout=10m
flux reconcile kustomization ntc-bootstrap -n flux-system --timeout=5m
flux reconcile kustomization ntc-migration -n flux-system --timeout=10m
flux reconcile kustomization ntc-worker -n flux-system --timeout=10m
kubectl -n network-telemetry get externalsecrets,job,pvc,pods
kubectl -n network-telemetry wait --for=condition=Complete job/ntc-migrate-v010 --timeout=5m
kubectl -n network-telemetry rollout status deployment/ntc-worker --timeout=5m
kubectl -n network-telemetry exec deployment/ntc-worker -- ntc --config /config/pihole/collector.yaml status
```

No command should print Kubernetes Secret data. Inspect redacted logs locally
if preflight fails; a successful Pod rollout alone does not prove ingestion.
In Grafana Explore use `SELECT count() FROM network_telemetry.v_dns_queries`
and `SELECT count() FROM network_telemetry.v_source_health`; verify counts
advance over multiple poll intervals, without exporting real telemetry. Check
spool status, disk utilization and health frequently. The collector polls
every 60s, uses an initial one-hour lookback and caps the spool at 128MiB
(logical queue; SQLite WAL and filesystem usage can be larger). It uses
Recreate and one replica to preserve single-writer watermark state.

## Pause or rollback

For an urgent pause, suspend the worker Kustomization and scale the worker to
zero. Then submit a reviewed GitOps change (replicas zero or suspension)
so the root reconciler cannot undo the pause. Never delete the PVC or
ClickHouse data; the worker state PVC has prune disabled. Keep the successful
migration ledger and tables intact; migrations are additive, not reversed.
For credential changes, wait for ESO, then coordinate a ClickHouse rollout
(for password hashes), and restart the worker to read refreshed environment
credentials; registry pull secrets rotate via ESO.
