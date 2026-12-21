# Intel vPro / AMT out-of-band recovery

Purpose: recover the four headless HP Elite Mini 800 G9 nodes even when SSH or
the Kubernetes API is unavailable. The Synology-hosted DMT Console is a
separate recovery plane. The existing Semaphore/Vault SSH route configures
running Linux hosts; it is **not** independent of Kubernetes/Vault availability.

## Safety and scope

- Recover and validate the control plane, etcd backup and Longhorn health before
  planned restarts. A successful cold power cycle does not establish NVMe
  reliability. Inspect SMART/NVMe error logs and keep the recovery backup.
- Use one worker as a canary, then the remaining workers, and the control plane
  last. Follow the normal maintenance/drain and recovery checkpoint process.
- The playbooks never reboot, power-cycle, unprovision, activate ACM, clear TPM,
  modify boot arguments, install Arch packages, touch NM configuration, or
  change Kubernetes resources. No externally exposed AMT ports or CIRA setup.
- AMT/firmware management is privileged infrastructure. Restrict AMT TCP 16993
  (management) and 16995 (redirection) to trusted management clients (including
  the Synology DMT Console). Do not expose either port to the internet.
  Same-L2 traffic may bypass routed firewall rules; enforce isolation at the
  network/switch layer as appropriate. Treat AMT credentials as break-glass
  secrets; retain physical recovery access and use unique passwords.
- The supplied AMT IP is an operator-reserved address, not automatically
  allocated by Ansible. Check DHCP pools, reservations and existing devices.
  Proposed plan only: master01 .210, worker01 .211 (previously observed),
  worker02 .212, worker03 .213; confirm each before use. OS IPs remain .200–.203.
- Config uses RPC v3.1.4 (Linux x64), pinned to the published SHA-256 release
  archive digest. Review/version upgrades separately. Operator-installed RPC
  at the managed path is accepted only if root-owned, non-symlink,
  non-group/world-writable and reporting the pinned version.

## Step 1: baseline inventory

The existing Homelab Ops Bash template can invoke the existing runner.
In Semaphore set script `scripts/lifecycle/semaphore-control-tower-run.sh`
with arguments:

```json
["playbook=playbooks/98-vpro-inventory.yml"]
```

Use the existing homelabs repository and branch and do not enable parallel
tasks. Optionally add `"limit=k8s-worker01"`. Run manually for the first time.
The runner retains pinned SSH host keys and Vault-signed ephemeral keys; only
this read-only inventory tolerates a failed direct SSH probe so that the
report can label that node inaccessible. If Vault or Semaphore is down, use
the independently running Synology DMT Console or physical access.

The inventory prints a consolidated Markdown table and per-node hardware,
BIOS, CPU, MEI, RPC, AMT version/build/SKU, mode, management IP, link, MAC,
TLS, serial device/getty, and AMT health checks. If RPC is absent, only
hardware/OS data is available; no installation occurs. A working system
Python or the existing control-tower standalone Python is required. No
password is required for basic hardware/MEI discovery; optional per-node
passwords allow authenticated health checks. Unknown or unreadable values
remain unknown. No AMT credentials or raw RPC output are printed.

The password-free collector uses raw SSH with the discovered interpreter,
without relying on Ansible's remote Python module staging. Optional password
checks use protected module stdin. The report includes sanitized transport
status (return code and output lengths) and authenticated-enrichment status.
A reachable node without a valid baseline marks the task failed; an
unavailable SSH node is identified separately. Failed authenticated
collection retains the password-free baseline. If the collector fails, do
not infer that the AMT hardware or firmware is absent from that result.

## Step 2: one-time physical BIOS/MEBx provisioning

Intel documents manual reactivation through MEBx as a supported path to ACM:
https://www.intel.com/content/www/us/en/support/articles/000091667.html

On the target node, attach monitor/keyboard and have encrypted-disk recovery
credentials available. Record existing AMT configuration and credentials if
already provisioned. Schedule a controlled restart after the maintenance gate.

1. Press Esc at HP startup and look for the Intel MEBx option, or try Ctrl+P
   during POST. If it is unavailable, inspect F10 > Advanced > Remote
   Management Options and confirm Intel AMT is enabled. Firmware menu names
   vary; do not reset the BIOS, TPM, Secure Boot or unrelated settings.
2. Log into MEBx using its local password, which can differ from the remote
   AMT admin password. If this is the first manual login, the default may be
   `admin`; change it when prompted. If the password is unknown, stop and
   follow the OEM recovery procedure.
3. For existing **CCM**: select **Unconfigure Network Access**, confirm
   (full unprovisioning if offered), then **Activate Network Access** and
   confirm. This intentionally clears AMT configuration, possibly including
   its address, credentials and TLS certificates. For pre-provisioned/ACM
   devices already configured correctly, do not unprovision them.
   For a new, unprovisioned device, manually activate network access.
4. Enable SOL and KVM in MEBx; leave IDER/storage redirection disabled.
   Under User Consent select None for the dedicated unattended homelab server.
   Keep AMT access restricted to management clients. This is not a suitable
   default on personal employee endpoints.
5. Where offered, set static AMT IPv4/mask/gateway and actual reachable DNS.
   Keep the OS address separate. Check power policy enables management
   in intended sleep/off states while AC power and wired link remain connected.
6. Save and boot Arch Linux. Confirm the OS and SSH are healthy. Do not use
   the previous host-based CCM activation command again.

See HP's model service guide for the BIOS options:
https://kaas.hpcloud.hp.com/pdf-public/pdf_10175415_en-US-1.pdf

## Step 3: post-ACM configuration playbook

Use the same Bash template mechanism, but require one explicit node:

```json
["playbook=playbooks/99-vpro-configure.yml", "limit=k8s-worker01"]
```

Configure the following runtime environment in Semaphore using the existing
protected environment/secret mechanism. Do not place the password in the Bash
arguments, Git, plain-text extra-vars, screenshots or task output.

| Runtime environment variable | Example / meaning |
|---|---|
| VPRO_AMT_PASSWORD_K8S_WORKER01 | Secret: actual remote AMT admin password (not Linux password) |
| VPRO_AMT_IP | Reserved address for the selected node, e.g. 172.16.20.211 |
| VPRO_AMT_GATEWAY | Defaults to 172.16.20.254; verify for the selected node |
| VPRO_AMT_DNS | Actual reachable IPv4 DNS server, required if changing AMT network |
| VPRO_APPLY | Omit for read-only plan; set exactly yes for supervised apply |
| VPRO_NETWORK_APPLY | Omit unless changing AMT IP/DHCP; set exactly yes only after reserving address and confirming untagged wired network has no AMT 802.1X profile |

Use separate per-node protected credentials named
`VPRO_AMT_PASSWORD_K8S_MASTER01`, `VPRO_AMT_PASSWORD_K8S_WORKER02`,
`VPRO_AMT_PASSWORD_K8S_WORKER03` and the matching target limit/IP. Never share
the same password across nodes. Keep write templates manual (no schedules).
Do not permanently leave apply approval enabled on general-purpose templates.

1. Run plan (VPRO_APPLY unset). If RPC is missing, plan reports the pinned
   install step; after approving installation, run inventory again. For
   CCM/pre-provisioning the play reports manual ACM required and never tries
   to activate or unprovision firmware. If the helper is missing during apply,
   it downloads the pinned archive on the node over HTTPS, verifies SHA256,
   extracts only the expected binary and installs it atomically; existing
   unexpected versions are not overwritten. If the node lacks working Python,
   MEI or HTTPS reachability, fix that separately.
2. Set VPRO_APPLY=yes on the single-node protected run after BIOS activation.
   The helper requires detected ACM, a readable local WSMAN session, explicitly
   supplied AMT IP, direct mode, and exactly one Intel CSME serial tty.
3. Static AMT IP/DHCP drift requires explicit VPRO_NETWORK_APPLY=yes plus a
   reachable DNS address. RPC's wired command disables existing AMT 802.1X
   profiles; do not approve it on a network that needs them. No network write
   when static address already matches. Gateway/DNS are only applied with
   an IP/DHCP change; independently inspect them if the address matches.
4. Configure TLS Server only if known different (None or ServerAndNonTLS);
   unknown or mutual TLS state fails safely. Enable KVM/SOL, disable storage
   redirection and set consent None if local health checks indicate drift.
   Enable/start the serial-getty using the uniquely detected CSME tty;
   do not assume ttyS4 on every node. No GRUB or kernel parameter change.
5. Verify read-back; repeat the plan for convergence. If the RPC reports
   disabled listener despite TCP 16995 being open (observed on worker01),
   local verification deliberately fails rather than asserting readiness.
   Inspect actual DMT connectivity before rerunning; don't blindly retry.

## Step 4: independent validation on the Synology

Use the DMT Console on Synology (not a Kubernetes workload). Update the device
entry with its AMT IP and admin password. Confirm new TLS certificate fingerprint
through a trusted path after unprovisioning; do not blindly accept a changed
certificate. Use TLS and ideally a trusted management CA or verified pinned
certificate. Protect the console UI and rotate exposed passwords.

From a trusted client/NAS, check port 16993 and 16995. In the console select
SOL, connect without a consent dialog, press Enter, authenticate as the normal
Linux user and run `hostname`, `tty`, `uptime`. Test KVM if available
(headless firmware may need a monitor or display emulator). Do not reboot a
live node merely for a connectivity check.

During a separate maintenance window test power-off/on and availability with
the OS shut down, with wired link and AC power kept connected. A passed local
RPC status is not proof of remote/session readiness. Capture acceptance
evidence for each node: ACM, static address, authenticated TLS, SOL without
local consent, correct tty, independent power management, reboot recovery.
Bootloader/initramfs serial output and encrypted-disk unlock are separate
follow-ups; inspect the actual boot configuration before changing it.

## References

- Intel manual ACM activation: https://www.intel.com/content/www/us/en/support/articles/000091667.html
- Intel control modes: https://software.intel.com/sites/manageability/AMT_Implementation_and_Reference_Guide/WordDocuments/clientcontrolmodeandadmincontrolmode.htm
- DMT RPC pinned release: https://github.com/device-management-toolkit/rpc-go/releases/tag/v3.1.4
- RPC command flags and read-back: https://github.com/device-management-toolkit/rpc-go/tree/v3.1.4/internal/commands
