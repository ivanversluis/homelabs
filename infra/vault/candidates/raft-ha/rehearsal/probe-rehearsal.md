# Vault Raft startup/liveness rehearsal — issue #356

**Synthetic rehearsal only.** This procedure never targets the production `vault`
namespace or the independent `vault-raft-restore-test` target. Keep the candidate
out of all live Kustomizations. Do not initialize existing Vault storage, remove
a voter, delete a PVC, or disrupt two members at once.

## Design

Chart **0.34.1** deploys Vault **2.0.4**. Its [server StatefulSet template](https://github.com/hashicorp/vault-helm/blob/v0.34.1/templates/server-statefulset.yaml#L168-L209)
renders readiness and liveness but not a server startup probe (the
`injector.startupProbe` setting is for a different container). Use the
chart-supported `server.livenessProbe.initialDelaySeconds` for the first
evidence-derived, bounded rehearsal. This keeps rendering simple and avoids
silently setting unsupported Helm values or introducing a post-renderer.

Keep readiness strict: active/standby HTTP 200; sealed/uninitialized fail
readiness (503/501). Liveness accepts a responding sealed/uninitialized member
(204) so a custodian can unseal it. Do not make readiness return 204 while sealed.
Do not override unavailable/removed HA status codes. See [Vault health API](https://developer.hashicorp.com/vault/api-docs/system/health)
and [Kubernetes probe semantics](https://kubernetes.io/docs/concepts/workloads/pods/probes/).

The existing 60-second startup delay is an **unproven baseline**, not an
approved bound. Measure container-start-to-first successful liveness response.
Set trial delay to the greater of 60 seconds and the rounded-up longest
observed startup, plus an explicitly chosen positive margin, subject to an
operator-approved finite cap. Require response time below the existing three
second probe timeout; a slow/failing endpoint is a separate investigation.
Keep period 5 seconds, timeout 3 seconds, two consecutive failures and one success
as in the pinned chart. After startup, the nominal failure-detection window is
roughly two periods plus timeout (13 seconds), followed by up to 30 seconds
termination grace and kubelet/runtime scheduling overhead. Measure the actual
hang-to-restart interval; this is **not** an RTO guarantee.

## 1. Read-only preflight

Require a confirmed context, three Ready synthetic voters, Autopilot healthy,
failure tolerance 1, all three PVCs Bound and Longhorn volumes healthy. Verify
the target is initialized and the synthetic shares, independently verified
snapshot and recovery operator are available. Confirm that the StatefulSet
strategy is OnDelete, and that no other member is restarting or catching up.
Do not proceed if any condition fails.

```bash
CTX="$(kubectl config current-context)"
NS=vault-raft-rehearsal
kubectl --context "$CTX" -n "$NS" get sts vault
kubectl --context "$CTX" -n "$NS" get pods,pvc
kubectl --context "$CTX" -n "$NS" get sts vault -o json \
  | jq '.spec.template.spec.containers[] | select(.name=="vault") | {livenessProbe,readinessProbe}'
# On the current active synthetic member, with trusted existing authentication:
# vault operator raft list-peers
# vault operator raft autopilot state
```

Record private local timings separately for scheduling, Longhorn attachment,
image/init-container completion, Vault config/Raft open, first sealed health,
manual join/unseal and readiness. Inspect *only synthetic* pod events and Vault
logs locally; compare elapsed milestones to isolate the slow stage. Volume
attach/mount before the Vault container starts is **not** part of the liveness
initial delay. Never publish event/log contents, node/volume identifiers, tokens,
shares, snapshots or live-system data.

## 2. Capture a baseline sample without changing probe settings

Requires Python 3, PyYAML, kubectl and an explicitly chosen context. On a
healthy, three-member rehearsal, select **one confirmed standby** (example
member 2 only if it actually is standby). Open two terminals. In terminal A,
from repository root, start the observer *before* replacement:

```bash
umask 077
EVIDENCE="$(mktemp -d)"
python3 scripts/lifecycle/vault-raft-probe-rehearsal.py observe \
  --context "$CTX" --member 2 --case follower-restart --wait-new \
  --sealed-seconds 15 --deadline-seconds 600 \
  > "$EVIDENCE/follower-restart.json"
```

The example 15-second hold and 600-second observer deadline are **test logistics,
not liveness settings**. The observer reads pod state, waits for a new pod UID,
forwards the selected pod locally, and samples the actual HTTP paths without
printing response bodies. It never writes Kubernetes resources, joins or
unseals a member. It records container age and approximate HTTP response latency
including port-forward overhead, restart count, sealed readiness status and
time to Ready. A failed observer is not a successful sample.

In terminal B, **only after the preflight and operator approval**, replace the
selected synthetic standby using the agreed maintenance procedure (no PVC
deletion). Wait for the observer to report the sealed observation gate.
Unseal the **same** existing member using distinct synthetic shares at the
interactive prompt; do not run init or force a join. Confirm all three voters,
Autopilot Healthy/FT=1, unchanged claims and synthetic fixture reads/writes before
the next operation. If the member will not return to Ready, stop; preserve
quorum, inspect the cause privately and restore the prior rehearsal settings
under the rollback gate below.

## 3. Render an evidence-derived trial (no apply)

Download and review the exact chart archive from the official HashiCorp Helm
repository first. Keep generated files in a private local directory. Choose
a positive margin and a hard upper limit based on the observed baseline and
agreed recovery window (do not enter a guessed measurement).

```bash
helm pull vault --repo https://helm.releases.hashicorp.com \
  --version 0.34.1 --destination "$EVIDENCE"
helm show chart "$EVIDENCE/vault-0.34.1.tgz"
helm --kube-context "$CTX" -n "$NS" list
# Confirm release chart/app are vault-0.34.1 / 2.0.4 before proceeding.
helm --kube-context "$CTX" -n "$NS" get values vault --all -o yaml \
  > "$EVIDENCE/prior-values.yaml"
read -r -p 'Startup margin (seconds): ' MARGIN
read -r -p 'Maximum permitted startup grace (seconds): ' MAX_GRACE
python3 scripts/lifecycle/vault-raft-probe-rehearsal.py prepare --trial \
  --sample "$EVIDENCE/follower-restart.json" \
  --chart "$EVIDENCE/vault-0.34.1.tgz" \
  --current-values "$EVIDENCE/prior-values.yaml" \
  --margin-seconds "$MARGIN" --max-grace-seconds "$MAX_GRACE" \
  --output "$EVIDENCE/trial"
test -f "$EVIDENCE/trial/RENDER-VALIDATED"
```

The helper checks the chart/version, renders baseline and trial values and
asserts strict readiness, enabled liveness, finite startup delay, OnDelete,
three replicas, the unchanged Raft claim template and absence of cluster-scoped
RBAC/webhooks. With current computed Helm values it preserves the existing release's complete
configuration, and rejects every rendered change outside the Vault server's
liveness block (including enabling diagnostic-disabled liveness). Compare the
baseline render with the actual Helm release before proceeding; investigate
any unrelated discrepancy, including chart or release drift.
`--trial` permits incomplete evidence for an **isolated pilot**; a complete
matrix is required without this flag. Never apply output without the marker
and manual render review. The candidate HelmRelease is not rewritten by
this helper.

## 4. Supervised trial and acceptance matrix

Save current synthetic Helm values locally (private file); compare those values,
the rendered trial and the current StatefulSet, especially the isolation
setting `server.authDelegator.enabled=false`, existing PVCs, anti-affinity,
injected init container and OnDelete. No automatic apply or production change
is authorized.

After operator approval, use the reviewed `probe-trial-values.yaml` and **local
pinned archive** to upgrade only the rehearsal Helm release, retaining existing
PVCs:

```bash
test "$NS" = vault-raft-rehearsal
test -f "$EVIDENCE/trial/RENDER-VALIDATED"
helm upgrade vault "$EVIDENCE/vault-0.34.1.tgz" --kube-context "$CTX" \
  -n "$NS" -f "$EVIDENCE/trial/probe-trial-values.yaml"
```

Do not use Helm `--atomic` or `--wait` because sealed members are intentionally
not Ready. Confirm OnDelete has not restarted any member. For each member, verify quorum, start the observer, replace only that
member, hold it sealed for **longer than the chosen startup grace plus two
probe periods**, then manually unseal and verify three healthy voters and
synthetic read/write. Use the same observed case labels:

| Case | Required observations |
| --- | --- |
| `fresh-pvc` | Fresh isolated follower join, readiness 501 before join/unseal, long startup not clipped. Use a separate supervised synthetic bootstrap; never delete an existing rehearsal PVC to manufacture this case. |
| `existing-pvc` | Sealed restart on retained Raft PVC; 204 liveness, 503 readiness until unseal. |
| `follower-restart` | One standby replacement, original claim retained, catch-up and healthy 3-voter quorum. |
| `leader-restart` | Only after followers validated; surviving quorum elects leader, synthetic reads/writes during outage, return to three voters. |
| `longhorn-reattach` | Confirm detach/reattach to the retained volume, timing before container start and startup latency separately; no loss of data or second-member disruption. |
| Post-start stall | With a confirmed healthy quorum and only a synthetic standby, operator-controlled process suspension/non-response after the startup window; record detection time, termination reason and restart count, unseal/rejoin as required and verify full recovery. Never simulate a stall on production or two members. |

The observer outputs only generic case/measurement fields, not logs or
credentials. For the intentional stall, an unexpected restart is the expected
test outcome: monitor pod events and timings privately instead of using the
normal-success observer as evidence. Confirm the restart is caused by failed
liveness, not OOM, probe transport error, or arbitrary pod deletion. For an
explicitly approved stall test on one confirmed synthetic standby (example
member 2 only if it is standby), verify there are three healthy voters, the
startup delay has elapsed, and the member is Ready. In that namespace only,
the operator can suspend the single Vault server process with SIGSTOP:

```bash
kubectl --context "$CTX" -n vault-raft-rehearsal exec vault-2 -c vault -- sh -ec '
  pid="$(pidof vault)"
  case "$pid" in ""|*[!0-9]*) exit 1 ;; esac
  args="$(tr "\000" " " < "/proc/$pid/cmdline")"
  case "$args" in *"vault server"*) kill -STOP "$pid" ;; *) exit 1 ;; esac
'
```

Time the first failed liveness probe, kubelet termination/restart and returning
sealed health; do not suspend another member or repeat the stall if it fails.
Restore the member under supervision, not through initialization or PVC removal.
After each case require stable restart counts, three healthy voters, FT=1 and
synthetic fixture continuity before proceeding.

Use the complete baseline/trial timing samples to rerender without `--trial`,
reassess the bound and repeat affected validations if it changes. Record the
root cause (or remaining uncertainty), full timing matrix, sealed behavior,
hang-detection bound, rollback result and owner approval **before** proposing
the measured value in the candidate HelmRelease. Keep #356 open until every
runtime gate passes. No production cutover is implied.

## Rollback/stop gate

Stop immediately on quorum loss, repeated restarts, invalid health, degraded
Longhorn, unexpected render, or any mismatch in namespace/context. Do not
restart the next pod. Restore the privately saved prior *rehearsal* Helm values
using the pinned local chart, verify OnDelete, and recover only the affected
member with original synthetic shares under operator supervision. Confirm
three voters and synthetic data continuity before proceeding. A temporary
diagnostic liveness disable is not a production-ready solution.
