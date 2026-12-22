# Vault production cutover — operator checklist (#256, #356)

**Review only.** This does not activate the Raft HelmRelease or change any
live Kustomization. Follow [migration design](vault-raft-migration.md) and
[probe acceptance](../../infra/vault/candidates/raft-ha/rehearsal/probe-rehearsal.md).
Keep production on the file backend until the owner clears every gate.
Never initialize migrated storage or run the legacy post-deploy script.

## 0. Gates and workstation

- Confirm the entire supervised rehearsal matrix, healthy three-voter quorum,
  restore, rollback and approved bounded grace. Preserve private evidence locally.
- Confirm independent admin SSH, original **production** threshold Shamir shares,
  authorized production login, a confirmed maintenance window, client write
  freeze (including automation/authentication), rollback deadline and operator.
- Prepare independent encrypted backup storage and access outside Kubernetes
  and Vault. Agree recovery objectives and daily snapshot scheduling/retention.
- Confirm all workers and Longhorn healthy; allow space for a 10Gi scratch claim
  and three 10Gi Raft claims. Use the existing chart 0.34.1 / Vault 2.0.4.
- Pause dependent jobs and external access under the maintenance plan. A
  Kubernetes readiness check does not freeze writes. Do not reopen clients until
  the owner accepts the migrated state; rollback loses subsequent writes.

Use a persistent trusted terminal. Keep all generated files out of Git. Use
an independently verified kubeconfig and context. Run each block only after the
preceding block succeeds; a failed check is a stop, not a reason to bypass it.

~~~bash
umask 077
read -r -p 'Verified Kubernetes context: ' CTX
kubectl --context "$CTX" get namespace vault
REPO=$(pwd) # run from the reviewed checkout of this repository
PROD=$(mktemp -d "$HOME/vault-prod-cutover.XXXXXXXX")
printf 'Private working directory: %s\n' "$PROD"
vp() { kubectl --context "$CTX" -n vault "$@"; }
kc() { kubectl --context "$CTX" "$@"; }
hp() { helm --kube-context "$CTX" -n vault "$@"; }
vp get pods,pvc -o wide
kc get nodes
kc -n longhorn-system get volumes.longhorn.io
kc get storageclass longhorn-worker
hp list
vp exec vault-0 -c vault -- vault status
~~~

Require the original initialized, unsealed file backend and one Ready member;
check chart and Live Helm release name/storage namespace against Flux history.
No production root token or Shamir share goes into argv, shell history, chat or Git.

~~~bash
vp exec -it vault-0 -c vault -- vault login -no-print
vp get sts vault -o json > "$PROD/sts-before.json"
vp get pod vault-0 -o json > "$PROD/pod-before.json"
vp get helmrelease vault -o json > "$PROD/helmrelease-before.json"
vp get pvc data-vault-0 -o json > "$PROD/pvc-before.json"
OLD_PV=$(jq -er '.spec.volumeName' "$PROD/pvc-before.json")
kc get pv "$OLD_PV" -o json > "$PROD/pv-before.json"
jq '{name:.metadata.name, class:.spec.storageClassName, reclaim:.spec.persistentVolumeReclaimPolicy}' "$PROD/pv-before.json"
hp get values vault --all -o yaml > "$PROD/helm-values-before.yaml"
hp get manifest vault > "$PROD/helm-manifest-before.yaml"
vp exec vault-0 -c vault -- vault secrets list -format=json > "$PROD/mounts-before.json"
vp exec vault-0 -c vault -- vault auth list -format=json > "$PROD/auth-before.json"
vp exec vault-0 -c vault -- vault policy list -format=json > "$PROD/policies-before.json"
kc get clustersecretstore vault-backend
kc get externalsecrets -A
~~~

Record private before/after hashes of an owner-selected existing KV value and SSH
CA public key (never print the KV value). Choose the actual paths from the live
configuration, and check the pipeline succeeded.

~~~bash
read -r -p 'Existing KV logical path: ' CHECK_KV
read -r -p 'Existing KV field: ' CHECK_FIELD
read -r -p 'SSH CA config path (mount/config/ca): ' CHECK_CA
(
  set -euo pipefail
  vp exec vault-0 -c vault -- vault kv get -field="$CHECK_FIELD" "$CHECK_KV" | sha256sum > "$PROD/kv-before.sha256"
  vp exec vault-0 -c vault -- vault read -field=public_key "$CHECK_CA" | sha256sum > "$PROD/ssh-ca-before.sha256"
)
~~~

Generate reviewed manifests from the **production** candidate, applying only the
locally approved evidence-derived delay. Do not copy rehearsal RBAC settings.

~~~bash
read -r -p 'Approved liveness startup delay in seconds: ' GRACE
python3 "$REPO/scripts/lifecycle/vault-prod-cutover.py" --work "$PROD" --grace "$GRACE"
helm pull vault --repo https://helm.releases.hashicorp.com --version 0.34.1 --destination "$PROD"
CHART="$PROD/vault-0.34.1.tgz"
helm show chart "$CHART"
for n in 1 2 3; do
  helm template vault "$CHART" -n vault -f "$PROD/values-$n.yaml" > "$PROD/render-$n.yaml" || break
done
~~~

Review all three renders, including the production ClusterRoleBinding, strict
readiness, bounded liveness, unchanged Service names, OnDelete strategy, exact
claim template, worker anti-affinity, and `authDelegator.enabled=true`. Compare
against the reviewed chart and live release. Review all generated helper
manifests; they must never enter a Flux Kustomization. The renderer is not an
approval and is not a live runtime test.

## 1. Suspend reconciliation and stop Vault

Discover the actual Flux owner from the live HelmRelease labels, and verify
the owning inventory. If another controller owns it, stop and coordinate that
controller too. Suspending a root Kustomization pauses its other reconciliation
work as well; do not suspend every Kustomization or Flux controller globally.

~~~bash
KNAME=$(jq -er '.metadata.labels["kustomize.toolkit.fluxcd.io/name"]' "$PROD/helmrelease-before.json")
KNS=$(jq -er '.metadata.labels["kustomize.toolkit.fluxcd.io/namespace"]' "$PROD/helmrelease-before.json")
kc -n "$KNS" get kustomization "$KNAME" -o json > "$PROD/kustomization-before.json"
jq '.status.inventory.entries[] | select(.id | contains("vault_vault"))' "$PROD/kustomization-before.json"
~~~

After the owner accepts downtime and verifies dependent writers have stopped:

~~~bash
(
  set -euo pipefail
  kc -n "$KNS" patch kustomization "$KNAME" --type=merge -p '{"spec":{"suspend":true}}'
  vp patch helmrelease vault --type=merge -p '{"spec":{"suspend":true}}'
  test "$(kc -n "$KNS" get kustomization "$KNAME" -o jsonpath='{.spec.suspend}')" = true
  test "$(vp get helmrelease vault -o jsonpath='{.spec.suspend}')" = true
  vp get sts vault -o json | jq -e '(.spec.persistentVolumeClaimRetentionPolicy.whenScaled // "Retain") == "Retain" and (.spec.persistentVolumeClaimRetentionPolicy.whenDeleted // "Retain") == "Retain"' > /dev/null
  test "$(kc get pv "$OLD_PV" -o jsonpath='{.spec.persistentVolumeReclaimPolicy}')" = Retain
  vp scale sts vault --replicas=0
  vp wait --for=delete pod/vault-0 --timeout=5m
  test "$(vp get sts vault -o jsonpath='{.spec.replicas}')" = 0
)
~~~

Verify suspension stays set, no reconciliation is in flight, no Vault server
pods remain, and the old claim is not mounted by any running pod. Stop if it
reappears. Do not delete the old PVC yet.

## 2. Cold backup and independent verification

~~~bash
(
  set -euo pipefail
  test "$(vp get sts vault -o jsonpath='{.spec.replicas}')" = 0
  test "$(vp get pvc data-vault-0 -o jsonpath='{.spec.volumeName}')" = "$OLD_PV"
  vp apply -f "$PROD/cold-reader.yaml"
  vp wait --for=condition=Ready pod/vault-prod-cold-reader --timeout=5m
  vp exec vault-prod-cold-reader -c loader -- tar -C /vault/data -czf - . > "$PROD/file-cold.tgz"
  test -s "$PROD/file-cold.tgz"
  gzip -t "$PROD/file-cold.tgz"
  (cd "$PROD" && sha256sum file-cold.tgz > file-cold.sha256 && sha256sum -c file-cold.sha256)
  vp exec vault-prod-cold-reader -c loader -- sh -ec 'cd /vault/data; find . -type f -exec sha256sum {} \; | sort' > "$PROD/source-files.sha256"
  test -s "$PROD/source-files.sha256"
  vp delete pod vault-prod-cold-reader --wait=true
)
~~~

Copy the cold archive, checksum and before-state PV/PVC/Helm/Flux metadata to
the independently accessible backup destination using the approved secure
transfer. Verify `sha256sum -c file-cold.sha256` **at that destination**. Protect
all files (they may contain private values). The in-cluster workstation is not
an independent backup. Stop here until the independent verification succeeds.

## 3. Restore a scratch copy; verify before releasing the old claim

~~~bash
(
  set -euo pipefail
  (cd "$PROD" && sha256sum -c file-cold.sha256)
  vp apply -f "$PROD/scratch-loader.yaml"
  vp wait --for=condition=Ready pod/vault-prod-scratch-loader --timeout=5m
  vp exec -i vault-prod-scratch-loader -c loader -- sh -ec 'test ! -e /vault/data/restored; mkdir -m 700 /vault/data/restored; tar -xzf - -C /vault/data/restored' < "$PROD/file-cold.tgz"
  vp exec vault-prod-scratch-loader -c loader -- sh -ec 'cd /vault/data/restored; find . -type f -exec sha256sum {} \; | sort' > "$PROD/scratch-files.sha256"
  cmp "$PROD/source-files.sha256" "$PROD/scratch-files.sha256"
  vp delete pod vault-prod-scratch-loader --wait=true
  vp get pvc
)
~~~

The next block releases the old claim name. Only run it after the owner has
confirmed the independent backup and scratch-copy verification. The original
physical PV remains retained; no PV deletion or force-finalizer removal.

~~~bash
(
  set -euo pipefail
  test "$(kc -n "$KNS" get kustomization "$KNAME" -o jsonpath='{.spec.suspend}')" = true
  test "$(vp get helmrelease vault -o jsonpath='{.spec.suspend}')" = true
  test "$(vp get sts vault -o jsonpath='{.spec.replicas}')" = 0
  test "$(vp get pvc data-vault-0 -o jsonpath='{.spec.volumeName}')" = "$OLD_PV"
  test "$(kc get pv "$OLD_PV" -o jsonpath='{.spec.persistentVolumeReclaimPolicy}')" = Retain
  test "$(vp get pvc data-vault-0 -o jsonpath='{.metadata.uid}')" = "$(jq -r '.metadata.uid' "$PROD/pvc-before.json")"
  vp get pods -o json | jq -e '[.items[].spec.volumes[]? | select(.persistentVolumeClaim.claimName == "data-vault-0")] | length == 0' >/dev/null
  cmp "$PROD/source-files.sha256" "$PROD/scratch-files.sha256"
  vp delete sts vault --cascade=orphan --wait=true
  vp delete pvc data-vault-0 --wait=true
  kc get pv "$OLD_PV" -o json | jq -e '.spec.persistentVolumeReclaimPolicy == "Retain"' >/dev/null
  vp apply -f "$PROD/destination.yaml"
  vp apply -f "$PROD/migration.yaml"
  vp wait --for=condition=Complete job/vault-prod-file-to-raft --timeout=10m
  vp logs job/vault-prod-file-to-raft -c migrate | grep -F 'All of the keys have been migrated.'
  NEW_PV=$(vp get pvc data-vault-0 -o jsonpath='{.spec.volumeName}')
  test -n "$NEW_PV"
  test "$NEW_PV" != "$OLD_PV"
  test "$(vp get pvc data-vault-0 -o jsonpath='{.spec.storageClassName}')" = longhorn-worker
  printf '%s\n' "$NEW_PV" > "$PROD/migrated-pv.txt"
  vp get pvc data-vault-0 -o json > "$PROD/migrated-pvc.json"
)
~~~

If the job fails, preserve the old PV, scratch and destination, and inspect
privately. Never rerun over nonempty Raft storage. No initialization. Verify
the completed migration job's pod no longer mounts the destination before
starting Vault; delete only this completed job if necessary after saving its
success marker privately.

## 4. Start one migrated member with Flux

Keep the parent suspended. Use the existing HelmRelease/Helm history, not a
second Helm installation. Verify the retained PV and new PVC binding again.
Disable Helm wait and failure remediation for this supervised migration only:
sealed pods cannot satisfy strict readiness yet. On failure suspend immediately;
an automatic rollback onto the migrated claim is unsafe.

~~~bash
(
  set -euo pipefail
  test "$(kc -n "$KNS" get kustomization "$KNAME" -o jsonpath='{.spec.suspend}')" = true
  test "$(vp get helmrelease vault -o jsonpath='{.spec.suspend}')" = true
  test "$(vp get pvc data-vault-0 -o jsonpath='{.spec.volumeName}')" = "$(cat "$PROD/migrated-pv.txt")"
  test "$(vp get pvc data-vault-0 -o jsonpath='{.status.phase}')" = Bound
  vp patch helmrelease vault --type=json --patch-file "$PROD/stage-1.json"
  vp patch helmrelease vault --type=merge -p '{"spec":{"suspend":false}}'
  vp wait --for=create sts/vault --timeout=10m
  vp wait --for=create pod/vault-0 --timeout=3m
  vp get sts vault -o json | jq -e '.spec.replicas == 1 and .spec.updateStrategy.type == "OnDelete" and .spec.volumeClaimTemplates[0].spec.storageClassName == "longhorn-worker"' >/dev/null
  vp wait --for=jsonpath='{.status.phase}'=Running pod/vault-0 --timeout=5m
)
vp exec vault-0 -c vault -- vault status
~~~

Expected initialized=true, sealed=true, storage=raft, original seal threshold.
If uninitialized or anything unexpected, suspend HelmRelease, stop Vault and
investigate the binding. **Never initialize.** Unseal using the actual original
production shares one at a time until the original threshold is reached:

~~~bash
vp exec -it vault-0 -c vault -- vault operator unseal
# Repeat at the hidden prompt using distinct original production shares.
vp wait --for=condition=Ready pod/vault-0 --timeout=5m
vp exec -it vault-0 -c vault -- vault login -no-print
vp exec vault-0 -c vault -- vault operator raft list-peers
~~~

Validate the original KV, CA, mounts, policies and auth before scaling.

~~~bash
(
  set -euo pipefail
  vp exec vault-0 -c vault -- vault kv get -field="$CHECK_FIELD" "$CHECK_KV" | sha256sum -c "$PROD/kv-before.sha256"
  vp exec vault-0 -c vault -- vault read -field=public_key "$CHECK_CA" | sha256sum -c "$PROD/ssh-ca-before.sha256"
  vp exec vault-0 -c vault -- vault secrets list -format=json | jq -S 'keys' > "$PROD/mounts-after.json"
  vp exec vault-0 -c vault -- vault auth list -format=json | jq -S 'keys' > "$PROD/auth-after.json"
  vp exec vault-0 -c vault -- vault policy list -format=json | jq -S 'sort' > "$PROD/policies-after.json"
  jq -S 'keys' "$PROD/mounts-before.json" | diff - "$PROD/mounts-after.json"
  jq -S 'keys' "$PROD/auth-before.json" | diff - "$PROD/auth-after.json"
  jq -S 'sort' "$PROD/policies-before.json" | diff - "$PROD/policies-after.json"
)
~~~

## 5. Add voters one at a time

~~~bash
vp patch helmrelease vault --type=json --patch-file "$PROD/stage-2.json"
vp wait --for=create pod/vault-1 --timeout=5m
vp wait --for=jsonpath='{.status.phase}'=Running pod/vault-1 --timeout=5m
vp exec vault-1 -c vault -- vault status
~~~

Only if the new member is sealed/uninitialized on a fresh claim, join and
unseal. Wait for healthy voting membership before scaling again.

~~~bash
vp exec vault-1 -c vault -- vault operator raft join http://vault-0.vault-internal:8200
vp exec -it vault-1 -c vault -- vault operator unseal
# Repeat with distinct original production shares until unsealed.
vp wait --for=condition=Ready pod/vault-1 --timeout=5m
vp exec vault-0 -c vault -- vault operator raft list-peers
vp exec vault-0 -c vault -- vault operator raft autopilot state
~~~

Two voters tolerate zero failures. Do not restart either member. When both
are healthy voters, proceed:

~~~bash
vp patch helmrelease vault --type=json --patch-file "$PROD/stage-3.json"
vp wait --for=create pod/vault-2 --timeout=5m
vp wait --for=jsonpath='{.status.phase}'=Running pod/vault-2 --timeout=5m
vp exec vault-2 -c vault -- vault status
~~~

For a verified fresh sealed/uninitialized member:

~~~bash
vp exec vault-2 -c vault -- vault operator raft join http://vault-0.vault-internal:8200
vp exec -it vault-2 -c vault -- vault operator unseal
# Repeat with distinct original production shares until unsealed.
vp wait --for=condition=Ready pod/vault-2 --timeout=5m
vp get sts vault
vp get pods -o wide
vp get pvc -o wide
vp exec vault-0 -c vault -- vault operator raft list-peers
vp exec vault-0 -c vault -- vault operator raft autopilot state
~~~

Require 3/3 Ready, distinct workers, three healthy voters, failure tolerance 1,
matching data and no unexpected restarts. Confirm PVC identity, Longhorn health,
and active/standby service endpoint behavior. Test controlled leader failover
within the maintenance window only after quorum is stable and a verified
independent Raft snapshot exists; never disrupt two voters.

## 6. Production validation and GitOps hand-back

~~~bash
vp get services
vp get endpointslices
vp get sa vault
kc auth can-i create tokenreviews.authentication.k8s.io --as=system:serviceaccount:vault:vault
kc get clustersecretstore vault-backend
kc get externalsecrets -A
~~~

Confirm Kubernetes auth via an actual ESO refresh (choose an approved existing
ExternalSecret, not all stores at once):

~~~bash
read -r -p 'Approved ExternalSecret namespace: ' ES_NS
read -r -p 'Approved ExternalSecret name: ' ES_NAME
kc -n "$ES_NS" annotate externalsecret "$ES_NAME" force-sync="$(date +%s)" --overwrite
kc -n "$ES_NS" get externalsecret "$ES_NAME" -o json | jq '{refreshTime:.status.refreshTime, conditions:.status.conditions}'
~~~

Wait for a new successful refresh timestamp, verify the expected target without
printing Secret contents, and compare with before-state. Validate OIDC admin
and reader workflows through the existing ingress, Kubernetes auth/RBAC, a
Semaphore SSH-certificate signing/recovery exercise using an approved test
job, and Prometheus/Grafana scrape/HA telemetry. Do not rotate or reconfigure
auth or SSH CA just to mask a migration error.

On the current active member (adjust if leader changes and log in using the
authorized production token), create and verify a Raft snapshot:

~~~bash
read -r -p 'Current active Vault pod: ' ACTIVE
(
  set -euo pipefail
  vp exec "$ACTIVE" -c vault -- vault operator raft snapshot save /tmp/vault-cutover.snap
  vp exec "$ACTIVE" -c vault -- cat /tmp/vault-cutover.snap > "$PROD/vault-cutover.snap"
  test -s "$PROD/vault-cutover.snap"
  REMOTE=$(vp exec "$ACTIVE" -c vault -- sha256sum /tmp/vault-cutover.snap | awk '{print $1}')
  LOCAL=$(sha256sum "$PROD/vault-cutover.snap" | awk '{print $1}')
  test "$REMOTE" = "$LOCAL"
  (cd "$PROD" && sha256sum vault-cutover.snap > vault-cutover.sha256)
)
~~~

Transfer to independent approved storage, verify the checksum there and remove
the temporary pod copy only after verification. Prove the daily backup cycle
and recovery access; do not promise a 24h RPO without a working schedule.

Only after all gates pass, use the generated `helmrelease-final.yaml` as the
reviewed **separate activation** change to `infra/vault/helmrelease.yaml`.
Review its diff, run the private-pattern checker in the trusted environment,
and require normal CI/review. The staging PR deliberately does not activate
anything. The final file has three replicas, production RBAC enabled, the
owner-approved startup grace and no maintenance wait override. Preserve Helm
history and disable failure remediation. Do not resume the parent while Git
still declares the old standalone backend. After the activation PR is merged,
verify the new source revision has been fetched; resume only the recorded
owner Kustomization and verify the resulting HelmRelease and three voters.
Do not delete the original retained PV, scratch claim or backup during the
rollback interval. Reopen approved clients after owner go decision.

~~~bash
SRC_KIND=$(jq -er '.spec.sourceRef.kind' "$PROD/kustomization-before.json")
SRC_NAME=$(jq -er '.spec.sourceRef.name' "$PROD/kustomization-before.json")
SRC_NS=$(jq -r '.spec.sourceRef.namespace // .metadata.namespace' "$PROD/kustomization-before.json")
test "$SRC_KIND" = GitRepository
kc -n "$SRC_NS" annotate gitrepository "$SRC_NAME" reconcile.fluxcd.io/requestedAt="$(date -Is)" --overwrite
kc -n "$SRC_NS" get gitrepository "$SRC_NAME" -o jsonpath='{.status.artifact.revision}{"\n"}'
~~~

Confirm the artifact revision includes the merged activation commit, and the
desired values have been reviewed. Do not execute the next block otherwise.

~~~bash
kc -n "$KNS" patch kustomization "$KNAME" --type=merge -p '{"spec":{"suspend":false}}'
kc -n "$KNS" annotate kustomization "$KNAME" reconcile.fluxcd.io/requestedAt="$(date -Is)" --overwrite
kc -n "$KNS" get kustomization "$KNAME"
vp get helmrelease vault
vp get sts,pods,pvc -o wide
~~~

Compare live HelmRelease values with the approved activation file and recheck
Autopilot after Flux has reconciled; keep maintenance in effect if the source
revision, backend, replicas or probe configuration differ.

## Rollback stop rule

If any cutover check fails: suspend HelmRelease and parent, freeze writes,
stop all Raft pods, retain every Raft PVC; preserve the original retained PV
and backup. Do not use Helm rollback blindly, delete PVs, clear finalizers or
initialize. Follow the [migration design rollback](vault-raft-migration.md#rollback)
using the recorded original PV identity and verified cold archive. Rebinding
the original local-path PV needs a reviewed claim reservation/rebind operation
with the old retained data and correct node affinity. Recover and validate
standalone before resuming the original Git revision. Any writes made after
the cold copy require an explicit replay/recovery decision.
