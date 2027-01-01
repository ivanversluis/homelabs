# Network Telemetry Collector worker (NTC #16)

This is the first ingestion stage: one Pi-hole v6 source, one collector and
ClickHouse HTTPS, no listener, external ingress, or new public routes.
The worker uses the approved v0.2.2 AMD64 release pinned to the digest
recorded by NTC's successful J5 GitOps handoff (workflow run 53177309938).
The completed v0.1.0 migration remains unchanged. The image uses UID/GID
65532 and its `ntc` entrypoint.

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
4. Generate the Pi-hole v6 application password (Settings > Web Interface/API,
   Expert mode > Configure app password). Leave app password configuration
   changes disabled. Pi-hole's built-in HTTPS listener will use a dedicated
   certificate for `pihole.pihole.svc.cluster.local`; the existing HTTP route,
   DNS ports and probes remain unchanged. No Kong or Cloudflare changes.

### Prepare TLS before the Pi-hole rollout

On the reviewed PR branch, pre-create the certificate resources in the existing
Pi-hole namespace. This is intentionally a pre-merge step on an existing
single-replica DNS service: avoid stopping Pi-hole while waiting for initial
certificate issuance. The same resources are declared in the Pi-hole Flux
Kustomization, so Flux adopts them after merge. On a new cluster cert-manager
reconciles them after the namespace is created; the Pod waits for its Secret.
No private key leaves the Pi-hole namespace.

```bash
kubectl apply -k services/dns/pihole/k8s/tls
kubectl -n pihole wait --for=condition=Ready certificate/pihole-ntc-ca --timeout=5m
kubectl -n pihole wait --for=condition=Ready certificate/pihole-ntc-server --timeout=5m
kubectl -n pihole get certificate pihole-ntc-ca pihole-ntc-server
```

Check the server DNS name and the CA chain before storing the app password.
Use only the public CA certificate, never the CA signing key or combined PEM:

```bash
set -o pipefail
umask 077
PIHOLE_CA=$(mktemp)
kubectl -n pihole get secret pihole-ntc-ca -o jsonpath='{.data.tls\.crt}' |
  base64 -d > "$PIHOLE_CA"
kubectl -n pihole get secret pihole-ntc-server-tls -o jsonpath='{.data.tls\.crt}' |
  base64 -d |
  openssl verify -CAfile "$PIHOLE_CA" -verify_hostname pihole.pihole.svc.cluster.local /dev/stdin
```

With a successful TLS verification, authenticate to the active Vault pod and
seed the NTC source secret (run from a trusted Bash session):

```bash
export ACTIVE=vault-0 # change to actual active member
kubectl -n vault exec -it "$ACTIVE" -c vault -- vault login -no-print
read -rsp 'Pi-hole app password: ' PIHOLE_APP_PASSWORD; echo
printf '%s' "$PIHOLE_APP_PASSWORD" | jq -Rs --rawfile ca "$PIHOLE_CA" \
  '{ca:$ca,app_password:.}' |
  kubectl -n vault exec -i "$ACTIVE" -c vault -- \
    vault kv put -mount=secret -cas=0 services/telemetry/ntc/pihole -
unset PIHOLE_APP_PASSWORD
rm -f "$PIHOLE_CA"
unset PIHOLE_CA
```

CAS 0 prevents overwriting any earlier entry. For existing entries, use a
reviewed, version-checked rotation rather than deleting the secret. No endpoint,
CIDR or CA private key is stored in this source secret. Worker egress is limited
to the Pi-hole namespace and workload selector on TCP 443, and Pi-hole admits
NTC worker pods on that port. DNS egress is limited to kube-system port 53.
The CA is dedicated to this service; monitor expiry and plan CA renewal with
overlapping trust before rotation. cert-manager renews the leaf; verify Pi-hole
serves the renewed certificate and schedule a rollout if it has not reloaded.
Do not restart the CA or discard its Secret on renewal.

Pi-hole is single-replica with a Recreate strategy: the first certificate
mount changes its Pod template and requires one brief, planned DNS interruption.
Before merging, ensure cert-manager reports both Certificates Ready and verify
the leaf/CA as above. Do not merge while DNS availability cannot tolerate a restart.

## Rollout

Three Flux reconcilers gate ingestion:
- `ntc-bootstrap`: ESO projects the private registry configuration, separate
  migrator/writer passwords, public ClickHouse and Pi-hole CA, and source config.
- `ntc-migration`: waits for bootstrap and ClickHouse. Executes the released
  NTC image's checksum-validated additive migrations once under the
  migrator identity; never copies SQL into the homelab repository. The
  versioned Job remains so Flux can track completion. On failure diagnose
  first, then delete only the failed Job and reconcile to retry the same
  idempotent migrations. For a future release or changed immutable Pod template
  use a reviewed new Job name. The v0.1.0 CLI parses the full config even for
  migrations, so its migration-only config declares a source without source
  credentials. The migration command uses only the ClickHouse destination.
- `ntc-worker`: waits for successful migration, Pi-hole and Longhorn. Preflight
  validates the configuration, verifies destination TLS/auth, tests writer
  INSERT grants without polling Pi-hole in init.
  The worker has no migration credential. The updated ClickHouse template
  uses a new ESO Secret name, triggering a rollout and preventing mounting
  the old grants; the preflight also rejects a stale usage-only server.

```bash
flux reconcile kustomization flux-system -n flux-system --with-source
flux reconcile kustomization pihole -n flux-system --timeout=5m
kubectl -n pihole rollout status deployment/pihole --timeout=5m
flux reconcile kustomization clickhouse-bootstrap -n flux-system --timeout=5m
flux reconcile kustomization clickhouse -n flux-system --timeout=10m
flux reconcile kustomization ntc-bootstrap -n flux-system --timeout=5m
flux reconcile kustomization ntc-migration -n flux-system --timeout=10m
flux reconcile kustomization ntc-worker -n flux-system --timeout=10m
kubectl -n network-telemetry get externalsecrets,job,pvc,pods
kubectl -n network-telemetry wait --for=condition=Complete job/ntc-migrate-v010-r1 --timeout=5m
kubectl -n network-telemetry rollout status deployment/ntc-worker --timeout=5m
kubectl -n network-telemetry exec deployment/ntc-worker -- ntc --config /config/pihole/collector.yaml status
```

No command should print Kubernetes Secret data. Inspect redacted logs locally
if preflight fails; a successful Pod rollout alone does not prove ingestion.
In Grafana Explore use `SELECT count() FROM network_telemetry.v_dns_queries`
and `SELECT count() FROM network_telemetry.v_source_health`; verify counts
advance over multiple poll intervals, without exporting real telemetry. Check
spool status, disk utilization and health frequently. The collector polls
every 60s, uses an initial 60-second lookback and caps the spool at 128MiB
(logical queue; SQLite WAL and filesystem usage can be larger). It uses
Recreate and one replica to preserve single-writer watermark state.

## Pause or rollback

For Pi-hole TLS rollback, pause the worker first, then revert only the Pi-hole TLS
mount, port and network policy changes by reviewed GitOps PR. Retain the DNS PVC,
and verify that the original HTTP route and DNS recovery work.

For an urgent pause, suspend the worker Kustomization and scale the worker to
zero. Then submit a reviewed GitOps change (replicas zero or suspension)
so the root reconciler cannot undo the pause. Never delete the PVC or
ClickHouse data; the worker state PVC has prune disabled. Keep the successful
migration ledger and tables intact; migrations are additive, not reversed.
For credential changes, wait for ESO, then coordinate a ClickHouse rollout
(for password hashes), and restart the worker to read refreshed environment
credentials; registry pull secrets rotate via ESO.

## v0.2.2 memory-only collector rollout (release gate)

The reviewed main release (NTC workflow run 53177309938, J1–J5 successful,
AMD64) is pinned by immutable build tag and manifest digest in worker init,
worker, and suspended operator-only import example. The completed migration
Job is unchanged: no DDL or namespace, credential, policy, route, or PVC
change. The release handoff helper remains the validation boundary for later
releases; never deploy the moving latest tag.

The worker uses source generation `memory-v1`, `query_store: memory`,
60-second initial lookback and 500-row pages at a 60-second minimum poll
interval. ESO projects a separate `collector-memory.yaml` key, mounted at
the worker's existing config path. The original disk-generation config is
retained for offline import only. The new state directory is
`/state/memory-v1` on the existing RWO claim; the old `/state/outbox.sqlite3`
and checkpoint are not migrated or reset. Init validates the configuration,
destination TLS/auth and all writer grants without Pi-hole requests; it
refuses to start if the old outbox contains pending events.

Before merging or resuming Flux, keep the old worker scaled to zero, confirm
no worker or import Pod is accessing the state, make an independent stopped
state backup, check that the old outbox is empty, confirm DNS/WebUI baseline,
and review available ClickHouse and Longhorn capacity. Query the reader view
for the latest prior DNS event time (aggregate only); it must precede the
new live start minus 60 seconds. Record the approved gap and cutoff locally.
Memory/disk native IDs are not proven equivalent, so historical and live time
ranges must not overlap. If the old outbox has pending events, stop and review
delivery rather than resetting it.

After review and merge, reconcile the Git repository and ntc-bootstrap first.
Wait for the ExternalSecret to be Ready and confirm the new key exists
without printing secret contents. Then resume and reconcile the worker.

```bash
flux reconcile source git flux-system -n flux-system
flux reconcile kustomization ntc-bootstrap -n flux-system
kubectl -n network-telemetry wait --for=condition=Ready externalsecret/ntc-pihole --timeout=3m
kubectl -n network-telemetry get secret ntc-pihole -o json |
  jq -e '.data | has("collector-memory.yaml")' >/dev/null
flux resume kustomization ntc-worker -n flux-system
flux reconcile kustomization ntc-worker -n flux-system --timeout=10m
kubectl -n network-telemetry rollout status deployment/ntc-worker --timeout=5m
kubectl -n network-telemetry exec deployment/ntc-worker -- ntc --config /config/pihole/collector.yaml status
```

Check Prometheus `up{job="ntc-worker"}`, accepted/delivered rates, completed scans,
collection lag, spool, circuit and errors alongside independent DNS latency and
WebUI probes. In Grafana Explore, query counts for the last five minutes from
the deduplicated DNS view; validate fresh data over multiple polls. A running Pod
is not sufficient. If the resolver becomes unstable or the worker reports a gap,
suspend and scale to zero; preserve both state directories and investigate. Do
not revert to online disk polling or reset memory anchors. Restart with the same
state only when continuity is verifiable; any new generation requires reviewed
non-overlapping coverage and state. HA is not claimed (single collector, Recreate).

For subsequent image-only updates the handoff script still verifies successful
main release evidence and preserves the replica count unless `--activate` is
explicitly passed. Review any state/config change separately.

### Historical import (operator-only, no Pi-hole API access)

The [suspended example Job](maintenance/ntc-import-job.example.yaml) is intentionally
not a Flux resource. It has no Pi-hole app password, no live Pi-hole PVC, no Pi-hole
CA mount and a separate network policy allowing only DNS and ClickHouse HTTPS.
Provide an existing read-only, standalone consistent SQLite backup and independent
resumable import state on suitable storage; this PR creates **no additional PVCs**.
The example still mounts the original disk-generation config, never the memory key.
Edit the time window, verified source generation and live cutoff, image digest,
and PVC names before review; use a unique Job name for each bounded invocation
with the same import-state claim. Explicitly unsuspend only when ClickHouse has
sufficient free capacity. Start with 1,000 records, not a full historical database.
The job stops after the row budget; inspect the redacted summary and rerun with
the same backup, date window and durable state until complete; failed writes replay.
No automatic import, no automatic retry Job, and no source retention change.
