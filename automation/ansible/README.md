# Homelab lifecycle Ansible content

Ansible execution layer for the kubeadm/Arch Linux homelab lifecycle control tower:

```text
GitHub = desired automation content   (this directory)
Ansible = execution mechanism         (this directory)
SemaphoreUI = control tower / orchestration
Vault = short-lived SSH trust and secrets
Flux = Kubernetes desired state
```

This directory now contains both the control-tower bootstrap/validation layer and the coordinated
platform-maintenance playbooks used for Arch Linux + Kubernetes lifecycle operations. See
[`../../docs/lifecycle/recurring-platform-upgrade.md`](../../docs/lifecycle/recurring-platform-upgrade.md)
for the tested recurring sequence.

## Layout

```text
inventories/homelab/       # explicit node addresses, never passwords/private keys
roles/
  control_tower_preflight/   read-only drift checks, run before every step
  vault_ssh_certificate/     configures Vault as the SSH client CA + signing role/policy
  ssh_automation_account/    creates the `ansible` account + certificate-only sshd trust
  control_tower_validation/  node-level positive checks
playbooks/
  00-control-tower-preflight.yml    read-only, admin route
  01-control-tower-smoke-test.yml   ping/raw connectivity, admin route
  05-control-tower-vault-ca.yml     configures Vault SSH CA (localhost -> Vault API only)
  10-control-tower-ssh-accounts.yml creates `ansible` account + CA trust, admin route
  50-maintenance-readiness.yml      read-only full-cluster maintenance gate
  60-wave3-preflight.yml             reusable coordinated platform preflight
  66-wave3-recovery-checkpoint.yml   etcd + Longhorn recovery checkpoint
  67-wave3-control-plane-upgrade.yml reviewed Kubernetes control-plane target
  68-wave3-worker-upgrade-canary.yml configured worker canary
  69-wave3-worker-upgrade.yml        one remaining worker per run
  70-wave3-control-plane-host-upgrade.yml control-plane host maintenance
  71-wave3-completion-gate.yml       final per-node + cluster gate
  90-control-tower-validation.yml    full validation, ansible-certificate route
  95-disk-report.yml                 read-only node filesystem report
  96-containerd-image-prune.yml      weekly CRI-native unused-image cleanup, serial per node
  97-disk-path-investigation.yml     manual read-only root and Longhorn disk drill-down
  98-vpro-inventory.yml              read-only Intel AMT hardware and health inventory
  99-vpro-configure.yml              manual single-node post-ACM reconciliation
  100-firmware-inventory.yml        fleet BIOS, device firmware, LVFS and tool inventory
  101-firmware-upgrade.yml          single-node bootstrap/plan/stage/verify
  102-kubernetes-oidc-inventory.yml read-only API authentication and kubeadm drift
  103-kubernetes-oidc-configure.yml supervised plan/runtime/persist reconciliation
```

## Two SSH routes

1. **Admin bootstrap route** (`control_tower_bootstrap: true`) — the existing interactive
   `admin`/`wheel` account, used only for the one-time run that creates the `ansible` account
   and installs the Vault CA trust anchor. Never uses `sshpass`.
2. **Ansible certificate route** (default) — a per-run ephemeral Ed25519 keypair signed by
   Vault for principal `ansible`, TTL ≤ 60 minutes. See
   `scripts/lifecycle/bootstrap-control-tower.sh` for how the keypair/certificate are
   generated, used, and destroyed.

## Running

```bash
cd automation/ansible
ansible-galaxy collection install -r requirements.yml
ansible-playbook playbooks/00-control-tower-preflight.yml
```

Prefer driving these playbooks through `scripts/lifecycle/bootstrap-control-tower.sh`, which
wires up the correct route, ephemeral credentials, and validation for each stage.

The recurring containerd image-prune task is provisioned idempotently in Semaphore by
`scripts/lifecycle/configure-semaphore-image-prune.sh`. See
[`../../docs/lifecycle/containerd-image-prune.md`](../../docs/lifecycle/containerd-image-prune.md)
for its schedule, output, and manual run procedure.

For read-only disk pressure investigation from Semaphore (no host shell login), use
`playbooks/97-disk-path-investigation.yml`. Provision its manual task template with
`bash scripts/lifecycle/configure-semaphore-disk-investigation.sh`; see
[`../../docs/lifecycle/disk-path-investigation.md`](../../docs/lifecycle/disk-path-investigation.md).

For Intel vPro out-of-band recovery, see the [ACM and SOL runbook](../../docs/lifecycle/vpro-amt.md).
The inventory is read-only; the configuration play defaults to plan-only and requires an explicit
single-node limit and intentional approval before changing firmware settings.

See the [firmware lifecycle runbook](../../docs/lifecycle/firmware-lifecycle.md) for BIOS,
AMT, TPM, storage and other firmware inventory, prerequisite provisioning, and approved upgrades.

## Non-negotiables

- Never store passwords, private keys, or Vault tokens in this repository.
- Never remove or weaken the `admin` break-glass account.
- Never disable global `PasswordAuthentication` — only the `ansible` account is
  certificate-only.
- Never widen the Semaphore→node SSH NetworkPolicy beyond the four explicit node `/32`s.

See the [Kubernetes OIDC lifecycle runbook](../../docs/lifecycle/kubernetes-oidc.md) for
read-only drift inventory, supervised reconciliation and headless device authentication.
