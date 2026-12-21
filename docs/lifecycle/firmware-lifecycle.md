# Firmware lifecycle (HP Elite Mini 800 G9)

This is separate from AMT configuration (98/99) and from ordinary Arch/Kubernetes
maintenance. Use the existing Vault-signed ephemeral SSH path in Semaphore. Do
not schedule write tasks or run maintenance templates concurrently. Keep physical
access, independent Synology DMT Console, LUKS recovery passphrases, verified
backups and stable AC power. Do not clear TPM, reset BIOS defaults, disable
Secure Boot or change AMT provisioning as a side effect of a firmware update.

## Reviewed vendor security baseline (2026-12-21)

| Component | Reviewed minimum / advisory | Source |
|---|---|---|
| HP U21 BIOS | 02.24.01, SP175455, CVE-2026-97631 | [HP HPSBHF04173](https://support.hp.com/ch-de/document/ish_16110859-16111615-16/hpsbhf04173) |
| Intel ME Corporate / AMT | 16.1.42.2872 in BIOS 02.23.00 / SP174207 | [HP SoftPaq release notes](https://ftp.hp.com/pub/softpaq/sp174001-174500/sp174207.html), [HPSBHF04147](https://support.hp.com/gb-en/document/ish_15558501-15558526-16/hpsbhf04147) |
| Nuvoton TPM 2.0 | 7.2.5.1, SP174106, if actual TPM vendor matches | [HP HPSBHF04164](https://support.hp.com/cl-es/document/ish_15969506-15970415-16/hpsbhf04164) |
| Secure Boot | BIOS 02.22.01 minimum for certificate preparations; actual DB/DBX still verify | [HP Secure Boot guidance](https://support.hp.com/nl-nl/document/ish_13070353-13070429-16?fallbackLocale=us-en&validated=true) |

02.24.01 is a minimum, not a guarantee of current compliance. Review HP's
current advisories and product-specific updates before each maintenance window.
The 02.23.00 release notes identify bundled ME, reference code, Super I/O,
PXE ROM, graphics GOP and USB-C PD firmware, but the newer SoftPaq's component
manifest must be verified separately. Never infer ME/TPM/NVMe firmware from
a BIOS version. TPM firmware words are reported raw (vendor-specific decoding).
Windows drivers do not apply to Arch Linux.

## 100 — inventory (weekly, non-mutating firmware/package state)

Existing Bash template script:

```text
scripts/lifecycle/semaphore-control-tower-run.sh
```

Arguments:

```json
["playbook=playbooks/100-firmware-inventory.yml"]
```

Optionally add `"limit=k8s-worker02"`. No extra secrets or variables. It prints
a consolidated plain-text table and per-node detail even when a host is offline.
Missing packages do not stop basic sysfs DMI, MEI, microcode, storage, NVMe,
Secure Boot and ESRT inventory. Existing pinned Intel RPC is queried without
password only if installed/trusted; it is never installed or reconfigured here.

With tools available the inventory reads TPM properties, NVMe SMART, ethtool
driver/firmware versions, installed Arch firmware/microcode packages and all
fwupd devices (BIOS, ME, TPM, UEFI dbx, NVMe, peripherals and other supported
devices). LVFS metadata refresh updates only the metadata cache; it never
installs firmware, enables remotes, uploads history, changes OS package
databases or touches Kubernetes. Cached pacman candidates are **not fresh
repository checks**. Missing/failed LVFS and non-LVFS vendor coverage remain
unknown, not compliant. No serials, MAC addresses, UUIDs or credentials are
printed. DeviceId is required to select the exact update on the same host.

## 101 — supervised maintenance (manual, explicitly one node)

Use the same Bash runner with:

```json
["playbook=playbooks/101-firmware-upgrade.yml", "limit=k8s-worker02"]
```

Use a dedicated **Semaphore environment variable group** (not arbitrary
extra-vars). The runner permits only one literal inventory hostname. Without
apply approval, all actions are plan/read-back only. Do not leave apply
approval enabled in general-purpose templates.

| Environment variable | Purpose |
|---|---|
| FIRMWARE_ACTION | `plan` (default), `bootstrap`, `stage`, `prepare-bios`, `verify` |
| FIRMWARE_APPLY | Exactly `yes` for mutation; unset otherwise |
| FIRMWARE_APPROVED_NODE | Exact target hostname; required for mutation |
| FIRMWARE_RECOVERY_CONFIRMED | `yes` after confirming physical/independent console, AC power, verified backups, LUKS recovery and reviewed release instructions |
| FIRMWARE_MASTER_APPROVED | `yes` for master only after workers verified; fresh checkpoint additionally enforced for flash preparation |
| FIRMWARE_DEVICE_ID | Exact 40-hex LVFS device ID (from 100) |
| FIRMWARE_VERSION | Exact offered release version, or reviewed HP U21 version for prepare-bios |
| FIRMWARE_SHA256 | Exact SHA-256 cabinet hash from 100 for LVFS only |

### 1. Prerequisite bootstrap and OS firmware packages

Inventory can run immediately; installing tools is a separate maintenance
operation. If missing, run 101 with FIRMWARE_ACTION=bootstrap and no apply to
see the current package/inventory state. After readiness playbook 50 passes,
set approval variables and FIRMWARE_APPLY=yes. This explicitly reuses the
existing wave3_node_upgrade role and its cluster/storage/Kubernetes repository
candidate/checkpoint gates, worker evacuation, full Arch synchronization,
reboot, and post-reboot checks. It installs fwupd, fwupd-efi, udisks2, efibootmgr, dmidecode, nvme-cli,
tpm2-tools, ethtool and intel-ucode in the same full pacman -Syu transaction;
linux-firmware and installed split firmware packages are upgraded normally.
This is **not firmware flashing**. It may upgrade other OS packages and
reboot; the reviewed Kubernetes target must remain unchanged, otherwise
follow the normal lifecycle first. Never run pacman -Sy <package>.

Start with designated canary worker02; wait for healthy cluster and
storage before each remaining worker. For the control plane, run 66 immediately
before bootstrap. Ensure the actual boot configuration loads installed CPU
microcode (check /sys/devices/system/cpu/cpu0/microcode/version and journal).
Do not edit bootloader/initramfs blindly. Run 100 again. For UEFI capsules,
verify UEFI mode, a correctly mounted EFI System Partition, accessible EFI
variables, and udisks2 availability; fwupd must explicitly offer the BIOS
update. Do not mount/modify the ESP or disable Secure Boot automatically.

### 2. Signed LVFS updates

For each available device, pick exactly one offered version and its cabinet
SHA-256 from the same host. Review vendor release notes, urgency and special
requirements (e.g. power cycle or TPM recovery). Set FIRMWARE_ACTION=stage,
FIRMWARE_DEVICE_ID, FIRMWARE_VERSION and FIRMWARE_SHA256, leaving apply unset
for a plan. The helper requires a unique currently offered upgrade from stable
LVFS, exact hash and HTTPS cabinet location from fwupd metadata. If LVFS offers
a U21 system BIOS below the reviewed December security minimum it is refused.
Unsupported/ambiguous/missing checksum devices require vendor review.

When ready, set FIRMWARE_APPLY=yes plus node and recovery approval. The role:
- validates fleet health/Longhorn redundancy/backup/Calico/Flux, confirms
  worker is not already cordoned or hosting Vault or Semaphore;
- reserves a root-only maintenance marker, cordons and drains workers using
  normal eviction (PDBs respected), waits for healthy volumes;
- downloads the reviewed cabinet from signed LVFS metadata over HTTPS,
  verifies its exact SHA-256, and invokes fwupd local-install for that device;
  native fwupd version, safety and signature requirements remain enabled.
  No force, downgrade, reinstall, unsafe flags, remote changes or reboot;
- records successful submission, leaves the worker cordoned. No next node or
  device until supervised reboot and positive read-back.

Firmware may apply live or be staged on disk until reboot. Do not force power
off during update. Update firmware in a separately supervised window with
monitor/keyboard or validated independent AMT console. Master01 requires
explicit approval and current checksum-verified etcd snapshot / ready Longhorn
SystemBackup from playbook 66 (max age two hours), and is last.

### 3. HP BIOS fallback when LVFS is absent or older

Use official SoftPaq SP175455 (02.24.01) or newer approved U21 release from
HP. Download from the HP advisory and verify model, firmware family and
authenticity. Do not run Windows EXE under Wine or flash arbitrary ROM files
from Linux. Check HP's [service manual](https://kaas.hpcloud.hp.com/pdf-public/pdf_10175415_en-US-1.pdf):
F10 > Update System BIOS, using HP network update or USB local media prepared
with the official SoftPaq's instructions. Review package's included flash
instructions (exact folder and filename are firmware-family dependent).

Run FIRMWARE_ACTION=prepare-bios with FIRMWARE_VERSION=02.24.01, first plan then
apply. It uses the same cluster gates, worker evacuation and exclusive marker
but does **not** flash anything. After successful preparation, flash manually,
reboot and verify as below. Other hardware without Linux support (such as
vendor-only Nuvoton TPM, SSD, NIC or PD updates) must use the applicable OEM
procedure, with same readiness/drain/recovery safeguards, and manual version
read-back; no generic firmware flashing or unsafe Windows driver installation.
Some TPM updates may be irreversible; verify TPM model and recovery before
following OEM procedure. No TPM clear/reset, even as a troubleshooting step.

### 4. Verify and finalize

After supervised boot and independent console checks, run 101 on the same
node with FIRMWARE_ACTION=verify and apply unset. Requires a boot ID change and
exact BIOS/selected LVFS device version read-back. Pending activation, failed
state or incomplete marker fails closed. Then apply with same approved node
and recovery confirmations to verify service health, uncordon the worker,
check cluster health again and remove marker. Rerun 100 and 98; check DMT TLS,
SOL, KVM, power state, current AMT IP and actual remote connectivity, and run
50/71 before moving to next node. BIOS updates can change boot settings;
ensure Vault unsealed and SSH/Kubernetes returned after master maintenance.

If failure occurs, do not automatically reboot, retry, delete marker or
uncordon. Inspect `/var/lib/homelab-maintenance/firmware-update.json`,
fwupd history, actual firmware, boot and cluster/Longhorn state. The
root-only marker intentionally blocks repeat flashing; if the operation
failed before flash, an operator must reconcile it and the cordon state
and remove only after independent evidence that no flash is pending.
The playbook cannot prove live external console or backup recovery; operator
approval and the separate validation are required. No live hardware flashing
is exercised by CI.

References: [fwupdmgr manual](https://man.archlinux.org/man/fwupdmgr.1.en),
[ArchWiki fwupd](https://wiki.archlinux.org/title/fwupd), and
[recurring lifecycle](./recurring-platform-upgrade.md).
