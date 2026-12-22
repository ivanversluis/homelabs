"""Read-only hardware inventory and approved, version/checksum-pinned LVFS updates.

Executed via raw SSH using the existing control-tower interpreter. Never installs
OS packages, changes BIOS settings, clears TPM, or reboots the host.
"""
import glob
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

PACKAGES = ["fwupd", "fwupd-efi", "udisks2", "efibootmgr", "dmidecode", "nvme-cli", "tpm2-tools", "ethtool",
            "intel-ucode", "linux-firmware", "linux"]
TOOLS = ["fwupdmgr", "efibootmgr", "udisksctl", "dmidecode", "nvme", "tpm2_getcap", "ethtool"]
BIOS_FLOOR = "02.24.01"
ME_FLOOR = "16.1.42"
MARKER = Path("/var/lib/homelab-maintenance/firmware-update.json")
DMI = Path("/sys/class/dmi/id")


class FirmwareError(Exception):
    pass


def clean(value, maxlen=160):
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value if value is not None else "")).split())[:maxlen]


def read(path):
    try:
        return clean(Path(path).read_text(errors="replace"))
    except OSError:
        return ""


def run(argv, timeout=60):
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", timeout=timeout,
                           env={**{k: v for k, v in os.environ.items() if k != "AMT_PASSWORD"}, "LC_ALL": "C"})
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired):
        return 125, "", ""


def json_command(argv, allowable=(0,)):
    rc, out, _ = run(argv)
    if rc not in allowable:
        return rc, None
    try:
        result = json.loads(out)
        return rc, result if isinstance(result, dict) else None
    except ValueError:
        return rc, None


def version_tuple(value):
    m = re.search(r"(?<![0-9])([0-9]+(?:\.[0-9]+){1,3})(?![0-9])", str(value))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def compare_floor(value, floor):
    current = version_tuple(value)
    target = version_tuple(floor)
    if not current:
        return "UNKNOWN"
    return "UPDATE REQUIRED" if current[:len(target)] < target else "MEETS BASELINE"


def boot_id():
    return read("/proc/sys/kernel/random/boot_id")


def package_data():
    result = []
    rc, listing, _ = run(["pacman", "-Qq"])
    split = sorted(p for p in listing.splitlines() if re.fullmatch(r"linux-firmware-[a-zA-Z0-9_-]+", p)) if rc == 0 else []
    for package in PACKAGES + split:
        rc, current, _ = run(["pacman", "-Q", package])
        installed = clean(current.partition(" ")[2]) if rc == 0 else "missing"
        rc, candidate, _ = run(["pacman", "-Si", package])
        match = re.search(r"^Version\s*:\s*(.+)$", candidate, re.M)
        result.append({"name": package, "installed": installed,
                       "cached_candidate": clean(match.group(1)) if rc == 0 and match else "unknown"})
    return result


def mei_data():
    # Kernel MEI sysfs and fwupd, when supported; never infer ME version from BIOS.
    return [{"device": Path(p).name, "firmware": read(Path(p) / "fw_ver")}
            for p in sorted(glob.glob("/sys/class/mei/mei*"))]


def amt_data():
    rpc = Path("/usr/local/sbin/intel-rpc-v3")
    result = {"version": "", "build": "", "status": "RPC absent/unusable"}
    if not rpc.is_file() or rpc.is_symlink():
        return result
    st = rpc.stat()
    if st.st_uid != 0 or st.st_mode & 0o022:
        return result
    flags = [str(rpc), "--json", "--no-color"]
    rc, version = json_command(flags + ["version"])
    if rc or not version or clean(version.get("version")).lstrip("v") != "3.1.4":
        return result
    rc, info = json_command(flags + ["amtinfo", "--ver", "--bld"])
    if not rc and info:
        result.update(version=clean(info.get("amt")), build=clean(info.get("buildNumber")))
        result["status"] = compare_floor(result["version"], ME_FLOOR)
    return result


def tpm_data():
    data = {"present": Path("/sys/class/tpm/tpm0").exists(),
            "generation": read("/sys/class/tpm/tpm0/tpm_version_major"),
            "manufacturer": "", "vendor": "", "firmware_words": []}
    if shutil.which("tpm2_getcap"):
        rc, out, _ = run(["tpm2_getcap", "properties-fixed"])
        if rc == 0:
            # Whitelist only non-identifying TPM version properties.
            for prop, field in [("TPM2_PT_MANUFACTURER", "manufacturer"),
                                ("TPM2_PT_VENDOR_STRING_1", "vendor")]:
                m = re.search(r"^" + prop + r":\s*\n((?:[ \t].*\n?)*)", out, re.M)
                if m:
                    value = re.search(r'^\s*value:\s*"?([^"\n]+)"?', m.group(1), re.M)
                    raw = re.search(r"^\s*raw:\s*(0x[0-9a-fA-F]+)", m.group(1), re.M)
                    data[field] = clean(value.group(1) if value else raw.group(1) if raw else "")
            for i in (1, 2):
                m = re.search(r"^TPM2_PT_FIRMWARE_VERSION_" + str(i) +
                              r":\s*\n\s*(?:raw:\s*)?(0x[0-9a-fA-F]+|[0-9]+)", out, re.M)
                data["firmware_words"].append(m.group(1) if m else "")
            # Vendor-specific decoding is not assumed; show the original words.
    return data


def nvme_data():
    result = []
    for path in sorted(glob.glob("/sys/class/nvme/nvme*")):
        name = Path(path).name
        if not re.fullmatch(r"nvme[0-9]+", name):
            continue
        entry = {"device": name, "model": read(Path(path) / "model"),
                 "firmware": read(Path(path) / "firmware_rev"), "smart": {}}
        if shutil.which("nvme"):
            rc, smart = json_command(["nvme", "smart-log", "-o", "json", "/dev/" + name])
            if rc == 0 and smart:
                for key in ["critical_warning", "media_errors", "num_err_log_entries",
                            "percentage_used", "available_spare", "unsafe_shutdowns", "temperature"]:
                    if key in smart:
                        entry["smart"][key] = clean(smart[key])
        result.append(entry)
    return result


def scsi_data():
    fields = ("vendor", "model", "rev")
    return [{**{"device": Path(p).name}, **{k: read(Path(p) / "device" / k) for k in fields}}
            for p in sorted(glob.glob("/sys/class/block/sd*"))
            if re.fullmatch(r"sd[a-z]+", Path(p).name)]


def ethernet_data():
    result = []
    for p in sorted(glob.glob("/sys/class/net/*")):
        dev = Path(p)
        if not (dev / "device").exists():
            continue
        entry = {"name": dev.name, "driver": "", "firmware": "",
                 "pci": read(dev / "device/vendor") + ":" + read(dev / "device/device")}
        if shutil.which("ethtool"):
            rc, out, _ = run(["ethtool", "-i", dev.name])
            if rc == 0:
                for field in ("driver", "firmware-version"):
                    m = re.search(r"^" + field + r":\s*(.*)$", out, re.M)
                    if m:
                        entry["firmware" if field == "firmware-version" else field] = clean(m.group(1))
        result.append(entry)
    return result


def efivar_bool(name):
    for p in glob.glob("/sys/firmware/efi/efivars/" + name + "-*"):
        try:
            b = Path(p).read_bytes()
            if len(b) == 5:
                return {0: "disabled", 1: "enabled"}.get(b[4], "unknown")
        except OSError:
            pass
    return "unknown"


def esrt_data():
    fields = ("fw_type", "fw_version", "lowest_supported_fw_version",
              "last_attempt_version", "last_attempt_status")
    return [{k: read(Path(p) / k) for k in fields}
            for p in sorted(glob.glob("/sys/firmware/efi/esrt/entries/entry*"))]


def strings(value):
    return [clean(v, 300) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def release_view(rel):
    sums = strings(rel.get("Checksum", []))
    hashes = []
    for value in sums:
        match = re.fullmatch(r"(?:SHA256\()?([0-9a-fA-F]{64})\)?", value, re.I)
        if match:
            hashes.append(match.group(1).lower())
    return {"version": clean(rel.get("Version")), "remote": clean(rel.get("RemoteId")),
            "urgency": clean(rel.get("Urgency")), "flags": strings(rel.get("Flags")),
            "sha256": hashes, "issues": strings(rel.get("Issues")),
            "locations": strings(rel.get("Locations"))}


def device_view(dev):
    rels = dev.get("Release", [])
    return {"id": clean(dev.get("DeviceId")), "name": clean(dev.get("Name")),
            "vendor": clean(dev.get("Vendor")), "version": clean(dev.get("Version")),
            "flags": strings(dev.get("Flags")), "status": clean(dev.get("UpdateState")),
            "releases": [release_view(r) for r in rels if isinstance(r, dict)] if isinstance(rels, list) else []}


def devices_from(data):
    if not isinstance(data, dict) or not isinstance(data.get("Devices"), list):
        return None
    return [device_view(d) for d in data["Devices"] if isinstance(d, dict)]


def fwupd_data(refresh=True):
    result = {"status": "NOT INSTALLED", "devices": [], "updates": []}
    if not shutil.which("fwupdmgr"):
        return result
    flags = ["fwupdmgr", "--json", "--no-unreported-check", "--no-remote-check"]
    rc, data = json_command(flags + ["--show-all", "get-devices"])
    if rc:
        rc, data = json_command(flags + ["get-devices"])
    devices = devices_from(data)
    if rc or devices is None:
        result["status"] = f"DEVICE ENUMERATION FAILED (rc={rc})"
        return result
    result["devices"] = devices
    if refresh:
        rc, _, _ = run(flags + ["--force", "refresh"], timeout=180)
        if rc != 0:
            result["status"] = f"METADATA REFRESH FAILED (rc={rc}); no verified update list"
            return result
    rc, data = json_command(flags + ["get-updates"], (0, 2))
    updates = devices_from(data)
    if updates is None:
        result["status"] = f"UPDATE QUERY UNVERIFIED (rc={rc})"
        return result
    result["updates"] = updates
    result["status"] = "UPDATES AVAILABLE" if updates else "NO LVFS UPDATES RETURNED"
    return result


def inventory(refresh=True):
    bios = read(DMI / "bios_version")
    model = read(DMI / "product_name")
    hp = model == "HP Elite Mini 800 G9 Desktop PC" and bios.startswith("U21")
    info = {"model": model, "bios": bios, "bios_date": read(DMI / "bios_date"),
            "bios_compliance": compare_floor(bios, BIOS_FLOOR) if hp else "UNKNOWN MODEL/FAMILY",
            "kernel": platform.release(), "microcode": read("/sys/devices/system/cpu/cpu0/microcode/version"),
            "uefi": Path("/sys/firmware/efi").is_dir(), "secure_boot": efivar_bool("SecureBoot"),
            "setup_mode": efivar_bool("SetupMode"), "esrt": esrt_data(),
            "mei": mei_data(), "amt": amt_data(), "tpm": tpm_data(), "nvme": nvme_data(),
            "scsi": scsi_data(), "ethernet": ethernet_data(), "packages": package_data(),
            "missing_tools": [x for x in TOOLS if not shutil.which(x)],
            "fwupd": fwupd_data(refresh)}
    if not model or not bios:
        raise FirmwareError("DMI product or BIOS version unreadable")
    return info


def validate_request(cfg):
    device, version, checksum = (cfg.get(k, "") for k in ("device", "version", "sha256"))
    if not re.fullmatch(r"[a-fA-F0-9]{40}", device):
        raise FirmwareError("Specify the exact 40-hex DeviceId from inventory")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+:-]{0,79}", version):
        raise FirmwareError("Specify the exact firmware release version")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", checksum):
        raise FirmwareError("Specify the exact LVFS cabinet SHA-256 from inventory")
    return device.lower(), version, checksum.lower()


def select_release(info, cfg):
    device, version, checksum = validate_request(cfg)
    if info["fwupd"]["status"] != "UPDATES AVAILABLE":
        raise FirmwareError("No current verified LVFS updates; bootstrap tools or use vendor procedure")
    # needs-reboot/needs-shutdown device flags often describe the mechanism,
    # not pending state. Treat actual UpdateState and activation flag as evidence.
    if any(d["status"].lower() in ("pending", "needs-reboot", "needs-activation", "needs-shutdown")
           or "needs-activation" in d["flags"] for d in info["fwupd"]["devices"]):
        raise FirmwareError("An existing device has pending firmware activation; finish that update first")
    matches = [(d, r) for d in info["fwupd"]["updates"] if d["id"].lower() == device
               for r in d["releases"] if r["version"] == version]
    if len(matches) != 1:
        raise FirmwareError("Requested version is not a unique currently offered upgrade")
    d, r = matches[0]
    current = [v for v in info["fwupd"]["devices"] if v["id"].lower() == device]
    if len(current) != 1 or current[0]["version"] != d["version"] or "updatable" not in current[0]["flags"]:
        raise FirmwareError("Device is not uniquely enumerated and updatable on this host")
    if d["version"] == version or r["remote"] != "lvfs" or checksum not in r["sha256"]:
        raise FirmwareError("Release is already installed, non-stable LVFS, or checksum differs")
    if (re.search(r"system firmware|system bios|^bios$", d["name"], re.I)
            and info["model"] == "HP Elite Mini 800 G9 Desktop PC"
            and compare_floor(version, BIOS_FLOOR) != "MEETS BASELINE"):
        raise FirmwareError("LVFS BIOS is below HP's December 2026 security floor")
    urls = [x for x in r["locations"] if x.startswith("https://")]
    if not urls:
        raise FirmwareError("No HTTPS cabinet location in signed LVFS metadata")
    # Avoid arbitrary URLs from external input. The URL is sourced only from signed LVFS metadata.
    return d, r, urls[0], checksum


def load_marker():
    try:
        return json.loads(MARKER.read_text())
    except (OSError, ValueError):
        raise FirmwareError("No readable firmware maintenance marker; investigate manually")


def write_marker(value, create=False):
    MARKER.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if create:
        # Atomic exclusive creation; a failed/unfinished run blocks another flash.
        fd = os.open(MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(value, f)
    else:
        with tempfile.NamedTemporaryFile(mode="w", dir=MARKER.parent, delete=False) as f:
            json.dump(value, f)
            name = f.name
        os.replace(name, MARKER)


def prepare_marker(cfg, info, kind):
    if MARKER.exists():
        raise FirmwareError("Previous firmware maintenance marker exists; verify/recover before retry")
    if not boot_id():
        raise FirmwareError("Cannot read boot ID")
    if kind == "bios":
        version = cfg.get("version", "")
        if (info["model"] != "HP Elite Mini 800 G9 Desktop PC" or not info["bios"].startswith("U21")
                or not re.fullmatch(r"\d{2}\.\d{2}\.\d{2}", version)
                or compare_floor(version, BIOS_FLOOR) != "MEETS BASELINE"
                or version_tuple(version) <= version_tuple(info["bios"])):
            raise FirmwareError("Require HP U21 BIOS target at/above floor and newer than current BIOS")
        marker = {"kind": "bios", "version": version, "before": info["bios"], "boot_id": boot_id()}
    else:
        d, r, _, checksum = select_release(info, cfg)
        marker = {"kind": "lvfs", "device": d["id"], "version": r["version"],
                  "before": d["version"], "sha256": checksum, "boot_id": boot_id()}
    marker["state"] = "prepared"
    return marker


def download(url, checksum, directory):
    path = Path(directory) / "approved.cab"
    digest, size = hashlib.sha256(), 0
    with urllib.request.urlopen(url, timeout=60) as response, path.open("wb") as file:
        if not response.geturl().startswith("https://"):
            raise FirmwareError("Firmware download redirected away from HTTPS")
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > 1024 * 1024 * 1024:
                raise FirmwareError("Cabinet exceeds 1 GiB limit")
            digest.update(chunk)
            file.write(chunk)
    if digest.hexdigest() != checksum:
        raise FirmwareError("Downloaded cabinet SHA-256 does not match approved release")
    return path


def stage(cfg, info):
    marker = load_marker()
    d, r, url, checksum = select_release(info, cfg)
    if (marker.get("state") != "prepared" or marker.get("kind") != "lvfs"
            or marker.get("device") != d["id"] or marker.get("version") != r["version"]
            or marker.get("before") != d["version"] or marker.get("sha256") != checksum
            or marker.get("boot_id") != boot_id()):
        raise FirmwareError("Prepared marker does not match current device/approval")
    with tempfile.TemporaryDirectory(prefix="homelab-firmware-") as directory:
        path = download(url, checksum, directory)
        marker["state"] = "in_progress"
        write_marker(marker)
        # Exact, checksum-pinned CAB and exact device, no force/reinstall/downgrade,
        # no disabled safety or TLS checks. No automatic reboot or report upload.
        rc, _, _ = run(["fwupdmgr", "--assume-yes", "--no-reboot-check",
                        "--no-unreported-check", "--no-device-prompt", "--no-remote-check",
                        "local-install", str(path), d["id"]], timeout=None)
        if rc != 0:
            raise FirmwareError(f"Firmware installation returned rc={rc}; inspect fwupd history, do not retry")
        marker["state"] = "awaiting_reboot"
        write_marker(marker)
    return marker


def verify(info):
    marker = load_marker()
    if marker.get("state") not in ("manual_ready", "awaiting_reboot"):
        raise FirmwareError("Previous flash not known successful; investigate before resuming")
    if not boot_id() or boot_id() == marker.get("boot_id"):
        raise FirmwareError("Supervised reboot required before firmware read-back")
    if marker["kind"] == "bios":
        if marker["state"] != "manual_ready" or version_tuple(info["bios"]) != version_tuple(marker["version"]):
            raise FirmwareError("Read-back BIOS differs from approved target")
    elif marker["kind"] == "lvfs":
        matching = [d for d in info["fwupd"]["devices"] if d["id"] == marker["device"]]
        if (marker["state"] != "awaiting_reboot" or len(matching) != 1
                or matching[0]["version"] != marker["version"]
                or "needs-activation" in matching[0]["flags"]
                or matching[0]["status"].lower() in ("pending", "needs-reboot", "needs-shutdown", "needs-activation", "failed", "failed-transient")):
            raise FirmwareError("FWUPD read-back not verified; inspect history/platform")
    else:
        raise FirmwareError("Unknown marker kind")
    return marker


def main():
    try:
        cfg = json.load(sys.stdin)
        action = cfg.get("action", "inventory")
        info = inventory(refresh=action in ("inventory", "plan", "prepare", "stage"))
        result = {"outcome": "ok", "inventory": info, "maintenance_pending": MARKER.exists()}
        if action in ("plan", "prepare"):
            kind = cfg.get("kind", "lvfs")
            marker = prepare_marker(cfg, info, kind)
            if action == "prepare":
                write_marker(marker, create=True)
            result["marker"] = marker
        elif action == "manual-ready":
            marker = load_marker()
            if (marker.get("kind") != "bios" or marker.get("state") != "prepared"
                    or marker.get("boot_id") != boot_id() or marker.get("before") != info["bios"]):
                raise FirmwareError("Manual BIOS preparation no longer matches approved host")
            marker["state"] = "manual_ready"
            write_marker(marker)
            result["marker"] = marker
        elif action == "stage":
            result["marker"] = stage(cfg, info)
        elif action == "verify":
            result["marker"] = verify(info)
        elif action == "complete":
            result["marker"] = verify(info)
            MARKER.unlink()
        elif action != "inventory":
            raise FirmwareError("Unknown firmware action")
    except (FirmwareError, OSError, ValueError, KeyError) as exc:
        # Never output raw exceptions with URLs, secrets, or serial identifiers.
        result = {"outcome": "error", "error": clean(exc) if isinstance(exc, FirmwareError) else type(exc).__name__}
    print("FIRMWARE_RESULT_JSON:" + json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
