# Cilium Zero Trust rehearsal — WSL2 / MicroK8s (#568)

**LAB ONLY.** This is an outage-tolerant, single-node Calico-to-Cilium replacement exercise with no production credentials/data. It tests Cilium and L7 authorization, not a supported live multi-node migration. It is intentionally not referenced from any Kustomize/Flux root. The [ADR](../../../../docs/architecture/adr/0002-cilium-zero-trust-egress.md) and [runbook](../../../../docs/lifecycle/cilium-migration.md) govern production.

Candidate Cilium chart: **1.20.6**. MicroK8s 1.35/stable (confirm supported patch/revision and existing version); supported Cilium Kubernetes versions 1.33–1.36. Lab values assume standard MicroK8s Pod CIDR 10.1.0.0/16, Service CIDR 10.152.183.0/24, IPv4, kube-proxy retained, standard snap CNI paths. If actual values differ, stop and adapt a reviewed copy instead of applying blindly.

## 0. Backup and reset (destructive only on the intended lab)

Use a dedicated WSL distro with systemd enabled and MicroK8s installed. No kubeconfig from the homelab is used. Do not copy production secrets, hostnames, manifests or credentials. Verify the distro name, node, number of nodes, current workloads and volumes. The reset will delete **all existing local MicroK8s resources, authentication, addons and storage**. It does not erase the entire WSL distro, but back it up externally first.

From WSL inside the intended lab:

```bash
echo "$WSL_DISTRO_NAME"
sudo microk8s status
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes -o wide
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods,pvc -A
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pv
sudo microk8s stop
```

From Windows PowerShell, after verifying the exact distro name (store backup in an owner-controlled encrypted location, not the repo):

```powershell
wsl --list --verbose
$Distro = Read-Host "Exact disposable MicroK8s WSL distro name"
$Backup = Read-Host "Full path for pre-reset WSL export TAR"
wsl --terminate $Distro
wsl --export $Distro $Backup
if ($LASTEXITCODE -ne 0) { throw "WSL export failed" }
Get-FileHash $Backup -Algorithm SHA256
wsl -d $Distro
```

Inside WSL, from the reviewed checkout of this PR:

```bash
sudo microk8s start
cd platform/networking/cilium/rehearsal
bash cilium-lab-reset.sh
```

The script requires WSL2, systemd, one local MicroK8s node, and typed confirmation. If the API is unhealthy or reset cannot complete, do not bypass the guard: use an isolated new WSL distro instead. If a previous Cilium installation left active CNI config/links or pods, reset alone is not proof of clean state. Stop and start from a clean lab/snapshot. Do not unregister an existing distro or flush host firewall/BPF maps.

## 1. Preflight and Calico baseline

```bash
sudo snap list microk8s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config version
uname -r
ps -p 1 -o comm=
findmnt -t bpf,cgroup2
sudo ls -la /var/snap/microk8s/current/args/cni-network
sudo ls -la /var/snap/microk8s/current/opt/cni/bin
sudo cat /var/snap/microk8s/current/args/kube-proxy
ip route
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system get ds,deploy,pods -o wide
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get ippools.crd.projectcalico.org
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods -A
# If available, inspect full kernel feature support:
sudo bpftool feature probe kernel
```

Compare [Cilium requirements](https://docs.cilium.io/en/stable/network/kubernetes/requirements/) with WSL kernel/BPF/cgroup, tunneling and feature output. WSL kernel support can vary. If unsupported or a container is unable to mount needed BPF/cgroup paths, stop and use Ubuntu VM with supported kernel rather than weaken security. Confirm one node, default Calico healthy, correct CIDRs, no other workload or external routes overlap. Verify kube-proxy present. If not installed or channel incompatible, install a fresh dedicated WSL MicroK8s after checking the Canonical installation guide; record exact snap revision, do not blindly upgrade your existing distro.

Enable built-in DNS if disabled, after reviewing the local official addon. Create a benign baseline pod in default namespace using a reviewed, pinned image; no secrets or production data:

```bash
sudo microk8s enable dns
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system rollout status deploy/coredns --timeout=180s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config run cilium-baseline --image=curlimages/curl:8.19.0 --restart=Never --command -- sleep 600
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config wait --for=condition=Ready pod/cilium-baseline --timeout=180s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config exec cilium-baseline -- curl -sS -o /dev/null -w '%{http_code}\n' --max-time 15 https://api.github.com/repos/octocat/Hello-World
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config delete pod cilium-baseline --wait=true
```

Expected 200; rate-limit or proxy failures invalidate the baseline. Verify exact image tag/digest and provenance before applying, including GitHub reachability. Record functional DNS and snapshot baseline. Optionally export this clean Calico state as a *separate* WSL backup (stop MicroK8s, terminate/export as above, restart). This is the rollback point, different from the pre-reset backup. Do not use prior export as proof that Calico recovery was tested.

## 2. Fetch and render pinned chart BEFORE removing Calico

Use MicroK8s's own Helm3 wrapper so the commands cannot target the production kubeconfig. If helm3 disabled, review the built-in addon then `sudo microk8s enable helm3`. Verify command/version. Use a private temp directory outside repo. Review official chart origin, pinned release, digests and signature/provenance if available. A locally computed checksum records the artifact but is not independent verification. If verification or compatibility is uncertain, stop.

```bash
LAB_DIR="$PWD"
ARTIFACTS=$(mktemp -d)
chmod 700 "$ARTIFACTS"
sudo microk8s helm3 repo add cilium https://helm.cilium.io/
sudo microk8s helm3 repo update
sudo microk8s helm3 pull cilium/cilium --version 1.20.6 --destination "$ARTIFACTS"
CHART="$ARTIFACTS/cilium-1.20.6.tgz"
sha256sum "$CHART"
sudo microk8s helm3 show chart "$CHART"
sudo microk8s helm3 show values "$CHART" > "$ARTIFACTS/upstream-values.yaml"
sudo microk8s helm3 template cilium "$CHART" -n kube-system --include-crds   -f "$LAB_DIR/cilium-microk8s-values.yaml" > "$ARTIFACTS/rendered.yaml"
less "$ARTIFACTS/rendered.yaml"
```

Confirm CNI snap paths, correct IPAM, kube-proxy replacement false, image versions/digests, privileges and Hubble/Envoy resources. Check no existing Cilium release or add-on; don't use the unpinned community Cilium addon alongside this chart. Keep chart and approved rendered manifests present locally; no remote apply.

## 3. Replace Calico (disposable, single node, explicit outage)

This is a candidate lab-only procedure with upstream Cilium chart and snap-specific path overrides. It is NOT the upstream dual-network migration and is untested on this WSL revision. No user workloads should remain. If the lab is not in exactly this state, stop. Confirm the local backup and review commands before running. Keep old Calico manifest/CRDs for rollback; do not delete the whole manifest or CRDs. DNS will be temporarily stopped so its sandbox is recreated under Cilium. No production cluster commands may be run here.

```bash
# Confirm local target and no non-system workload, persistent volumes or existing Cilium.
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes -o wide
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods -A
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pv
sudo microk8s helm3 --kubeconfig=/var/snap/microk8s/current/credentials/client.config list -A
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system get ds/calico-node deploy/calico-kube-controllers
sudo cp /var/snap/microk8s/current/args/cni-network/cni.yaml "$ARTIFACTS/calico-cni.yaml"
sudo microk8s disable dns
# Check no remaining ordinary pods; do not continue if any remain.
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods -A
```

After the explicit operator go-ahead for this lab only:

```bash
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system delete deploy/calico-kube-controllers ds/calico-node --wait=true --timeout=120s
sudo microk8s helm3 --kubeconfig=/var/snap/microk8s/current/credentials/client.config install cilium "$CHART" -n kube-system -f "$LAB_DIR/cilium-microk8s-values.yaml"
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system rollout status ds/cilium --timeout=300s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system rollout status ds/cilium-envoy --timeout=300s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status --verbose
sudo ls -la /var/snap/microk8s/current/args/cni-network
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods -A
```

Cilium exclusive CNI configuration should rename conflicting Calico conflists, not delete the saved manifest. Verify the active CNI file is Cilium and no Calico controller/node pod has returned. Check no unexpected Calico routes/interface conflicts; if encountered, stop and restore clean baseline, not an arbitrary iptables flush. Re-enable DNS and verify Hubble:

```bash
sudo microk8s enable dns
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system rollout status deploy/coredns --timeout=180s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system rollout status deploy/hubble-relay --timeout=180s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes,pods -A
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system get pods -l k8s-app=kube-dns --show-labels
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get crd ciliumnetworkpolicies.cilium.io
```

Check endpoint health and expected CoreDNS label; adjust reviewed lab DNS CNP only if label differs. Snapshot evidence locally and confirm DNS/HTTP from a disposable baseline pod before creating restrictive policies. Check Calico does not reappear after MicroK8s restart (see section 5); if it does, rollback. Do not assume MicroK8s upgrade hooks support Cilium.

## 4. GitHub TLS and repository-level policy pilot

The demo authorizes only the public benign `octocat/Hello-World` REST repo metadata and Git smart HTTP read operations; no access token, no actual write, no malware. It distinguishes an unauthorized repo on the **same host** and a distinct unauthorized ServiceAccount. The CA is short-lived, generated locally and trusted only by the two client pods. Envoy validates upstream using the WSL public CA bundle (review for corporate/private roots). Never disable TLS verification.

Review and approve local manifests and the exact client image sources before execution. Apply in order, not through active Flux; namespace and credentials precede policy and client pods. Lab CA private key is destroyed after generation; reissue with a fresh CA and recreate clients if expired. Existing lab Secret names must not exist; do not overwrite unknown objects.

```bash
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply --dry-run=server -f cilium-lab-namespace.yaml
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply -f cilium-lab-namespace.yaml
bash cilium-lab-certificates.sh
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply --dry-run=server -f cilium-lab-policy.yaml
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply -f cilium-lab-policy.yaml
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n cilium-rehearsal get cnp,netpol
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply --dry-run=server -f cilium-lab-clients.yaml
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config apply -f cilium-lab-clients.yaml
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n cilium-rehearsal wait --for=condition=Ready pod/github-reader pod/no-github --timeout=180s
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg endpoint list
```

In a second terminal, collect live Hubble evidence. If bundled Hubble client is unavailable, install the pinned reviewed official Hubble CLI locally and use port-forward to relay; or use `cilium-dbg monitor -t l7` / `-t drop` to capture verdicts. Never share raw sensitive logs.

```bash
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system exec ds/cilium -c cilium-agent -- hubble observe --namespace cilium-rehearsal --follow
```

Run the checks from repo directory:

```bash
bash cilium-lab-test.sh
```

The test script expects an HTTP 200 on allowed path and 403 on prohibited L7 operations (not a timeout or GitHub error). Confirm Hubble shows actual proxy DENIED verdicts; 403 alone is not proof, including rate-limit responses. L3/L4 blocked tests require transport failure **and dropped policy verdict**; DNS or certificate errors are not an acceptable substitute. If allowed baseline fails, do not widen paths/methods blindly; check exact host/path observed (Git smart HTTP query handling and case, upstream trust, DNS and policy regeneration). Record failure and revise reviewed policy. No GitHub writes are performed; the POST check uses no credentials and targets repo metadata, not a write endpoint. Git ls-remote proves fetch negotiation, not a full clone.

Additional manual validation (all benign, use approved public endpoints and Hubble):
- Run a shallow clone of the allowed Git repository inside git container: `sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n cilium-rehearsal exec github-reader -c git -- git -c http.sslCAInfo=/etc/cilium-lab/ca.crt -c http.sslVerify=true clone --depth=1 https://github.com/octocat/Hello-World.git /tmp/cilium-test-repo`. Confirm clone; do not run any repo code.
- Verify unrelated FQDN / unapproved DNS resolver / UDP 443 / direct-IP or alternative Git transport denied, using reviewed tools and known benign destinations. A shared IP may still route to Envoy; prove host/path/TLS restrictions with Hubble rather than equating IP deny with repo authorization.
- Without lab CA, authorized HTTPS should fail certificate verification (no `-k`). Verify upstream cert validation failure using an isolated negative trust test only; do not inject invalid root into production.
- Verify no broad overlapping egress rules (including cluster-wide CNP), no hostNetwork clients and no API tokens in clients. Exercise policy update with a revised exact path in a reviewed local file, then restore and rerun tests.
- Measure pod CPU/memory, DNS timings, allowed HTTP p95 and verify Hubble relay health. Metrics locally only; no sensitive logs or keys committed.

## 5. Restart, cleanup and rollback

While lab CA is valid, after saving evidence: restart only the disposable MicroK8s snap (`sudo snap restart microk8s`), wait for readiness; verify Cilium remains the sole active CNI, CoreDNS, Hubble, clients and policy tests again. If Calico reappears or Cilium fails, record failure and restore baseline. Do not claim persistence just from a healthy DaemonSet.

Clean the pilot only (leave Cilium intact):

```bash
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config delete ns cilium-rehearsal --wait=true
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n kube-system delete secret cilium-lab-api-tls cilium-lab-git-tls cilium-lab-upstream-ca
```

For definitive rollback/rehearsal failure restore the **clean Calico WSL export** into a new isolated distro (do not unregister or overwrite the old one). Stop the tested distro before starting the restored one to avoid concurrent MicroK8s clusters with conflicting addresses/ports. Export/import only onto an encrypted owner-controlled directory.

```powershell
# In PowerShell, with tested distro stopped, choose NEW name and empty install dir.
$RestoreName = Read-Host "New isolated WSL restore distro name"
$RestoreDir = Read-Host "New empty install directory"
$CalicoBackup = Read-Host "Path to clean Calico WSL export TAR"
wsl --import $RestoreName $RestoreDir $CalicoBackup --version 2
if ($LASTEXITCODE -ne 0) { throw "WSL import failed" }
wsl -d $RestoreName
```

From restored distro, start MicroK8s, confirm Calico node/controller healthy and active config is Calico, verify no Cilium and rerun baseline DNS/HTTP and policy checks. Record recovery time. WSL imports may need unique hostname/systemd configuration and may change node IP; if recovery fails, report it as failed and use a new dedicated VM for representative testing. No arbitrary network cleanup. A second lab run can use the guarded reset on the fresh baseline; a Cilium-era reset does not guarantee Calico restoration.

## 6. Evidence to return (no raw keys/logs)

| Check | Expected | Result |
| --- | --- | --- |
| Reset + Calico baseline | Clean, DNS and REST 200 | NOT RUN |
| Cilium takeover | Single active CNI, healthy API, DNS, Envoy/Hubble | NOT RUN |
| REST allow | 200 + forwarded verdict | NOT RUN |
| REST wrong repo/method/GraphQL | 403 + L7 deny verdict | NOT RUN |
| Wrong SA / alternative transport | Transport failure + policy drop | NOT RUN |
| Git read + wrong repo | Approved ls-remote/clone; denied other repo | NOT RUN |
| DNS/direct/alternate transports | Verified policy verdicts | NOT RUN |
| TLS negative, restart, policy persistence | Verified failure closed and stable restart | NOT RUN |
| Recovery | Restored Calico and repeated functional tests | NOT RUN |
| Multi-node kubeadm with matching production BGP/policy | Separate required rehearsal; WSL cannot prove | NOT RUN |

Record versions, test timestamps, elapsed rollback time, sanitized Hubble verdict/counts, CPU/memory/latency, differences and failures. No production secrets or domain names. #568 remains open until the runtime evidence and limitations are accepted; #569 remains blocked.

References: [MicroK8s on WSL2](https://canonical.com/microk8s/docs/install-wsl2), [CNI paths](https://canonical.com/microk8s/docs/configure-cni), [reset command](https://canonical.com/microk8s/docs/command-reference), [Cilium Helm values](https://docs.cilium.io/en/stable/helm-reference/), [TLS policy](https://docs.cilium.io/en/stable/security/tls-visibility/).
