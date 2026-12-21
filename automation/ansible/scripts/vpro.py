"""Local Intel AMT inventory/reconciliation; executed as root over existing SSH.
Configuration enters through stdin; passwords only enter the RPC child environment.
Never emit raw RPC output, passwords, or command lines.
"""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

RPC = Path("/usr/local/sbin/intel-rpc-v3")
VERSION = "3.1.4"
ASSET = "rpc_linux_x64.tar.gz"
URL = f"https://github.com/device-management-toolkit/rpc-go/releases/download/v{VERSION}/{ASSET}"
SHA256 = "eb0415099438f160638b42de9c4021e8e2a73cb105cd2c8611a4fc97717fad3f"
PCI = Path("/sys/bus/pci/devices")
TTY = Path("/sys/class/tty")
DMI = Path("/sys/class/dmi/id")


class VProError(Exception):
    pass


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def run(argv, password="", timeout=45):
    env = os.environ.copy()
    env.pop("AMT_PASSWORD", None)
    if password:
        env["AMT_PASSWORD"] = password
    try:
        return subprocess.run([str(x) for x in argv], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, env=env, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def rpc_json(args, password=""):
    result = run([RPC, "--json", "--no-color", *args], password, timeout=90)
    if result is None:
        return {}
    # 'status' deliberately exits nonzero when health is not ready.
    try:
        value = json.loads(result.stdout)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def rpc_version():
    return str(rpc_json(["version"]).get("version", "")).lstrip("v") if RPC.is_file() else ""


def pci_inventory(prefix):
    return [{"address": p.name, "vendor": read(p / "vendor"), "device": read(p / "device"),
             "driver": (p / "driver").resolve().name if (p / "driver").exists() else ""}
            for p in sorted(PCI.glob("*")) if read(p / "class").startswith(prefix)]


def sol_ttys():
    # Match the Intel CSME KT function, not an arbitrary ttyS device. A PCI
    # address can change, so require Intel serial function 3 with HECI sibling.
    sol_pci = []
    for dev in PCI.glob("*"):
        if (dev.name.endswith(".3") and read(dev / "vendor") == "0x8086"
                and read(dev / "class").startswith("0x0700")
                and read(PCI / (dev.name[:-1] + "0") / "vendor") == "0x8086"
                and read(PCI / (dev.name[:-1] + "0") / "class").startswith("0x0780")):
            sol_pci.append(dev.name)
    return sorted(tty.name for tty in TTY.glob("ttyS*")
                  if re.fullmatch(r"ttyS[0-9]+", tty.name)
                  and any(pci in (tty / "device").resolve().parts for pci in sol_pci)
                  and Path("/dev", tty.name).exists())


def mei_present():
    return any(Path("/dev").glob("mei[0-9]*"))


def unit_state(tty):
    unit = f"serial-getty@{tty}.service"
    enabled = run(["systemctl", "is-enabled", unit])
    active = run(["systemctl", "is-active", unit])
    return {"enabled": enabled.stdout.strip() if enabled else "unknown",
            "active": active.stdout.strip() if active else "unknown"}


def trusted_rpc():
    if not RPC.is_file() or RPC.is_symlink():
        return False
    st = RPC.stat()
    return st.st_uid == 0 and not st.st_mode & 0o022 and os.access(RPC, os.X_OK)


def inventory(password=""):
    ttys = sol_ttys()
    cpu = next((x.split(":", 1)[1].strip() for x in read(Path("/proc/cpuinfo")).splitlines()
                if x.startswith("model name") and ":" in x), "")
    info, status, version = {}, {}, ""
    if trusted_rpc():
        version = rpc_version()
        if version == VERSION:
            info = rpc_json(["amtinfo", "--ver", "--bld", "--sku", "--uuid", "--mode",
                             "--lan", "--hostname", "--dns", "--provisioningState"], password)
            status = rpc_json(["status"], password)
    evaluation = status.get("evaluation", {})
    checks = {x["id"]: {"status": x.get("status", "unknown"), "message": x.get("message", "")}
              for x in status.get("checks", []) if isinstance(x, dict) and "id" in x}
    # Allowlist firmware fields rather than logging the entire RPC response.
    wired = info.get("wiredAdapter") or {}
    return {
        "hardware": read(DMI / "product_name"), "bios": read(DMI / "bios_version"),
        "bios_date": read(DMI / "bios_date"), "cpu": cpu, "kernel": platform.release(),
        "arch": platform.machine(), "mei": mei_present(), "rpc": version or "missing/unusable",
        "heci_pci": pci_inventory("0x0780"), "serial_pci": pci_inventory("0x0700"),
        "ethernet_pci": pci_inventory("0x0200"),
        "amt": info.get("amt", ""), "build": info.get("buildNumber", ""),
        "sku": info.get("sku", ""), "features": info.get("features", ""),
        "uuid": info.get("uuid", ""), "mode": info.get("controlMode", evaluation.get("detectedState", "unknown")),
        "provisioning": info.get("provisioningState", ""),
        "os_ip": wired.get("osIpAddress", ""), "amt_ip": wired.get("ipAddress", ""),
        "dhcp": wired.get("dhcpEnabled"), "mac": wired.get("macAddress", ""),
        "link": wired.get("linkStatus", ""), "dns_suffix": info.get("dnsSuffix", ""),
        "tls": evaluation.get("tlsMode", ""), "health": evaluation.get("overallResult", "unknown"),
        "checks": checks, "sol_ttys": ttys,
        "getty": unit_state(ttys[0]) if len(ttys) == 1 else {},
    }


def install_rpc():
    if platform.machine() != "x86_64":
        raise VProError("Pinned RPC release requires x86_64")
    if RPC.exists() or RPC.is_symlink():
        raise VProError("Existing RPC is untrusted or not the pinned version; review manually")
    # Pin upstream release tarball, do not extract arbitrary archive members.
    with urllib.request.urlopen(URL, timeout=30) as response:
        archive = response.read(10 * 1024 * 1024 + 1)
    if len(archive) > 10 * 1024 * 1024 or hashlib.sha256(archive).hexdigest() != SHA256:
        raise VProError("RPC release SHA256 verification failed")
    import io
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        member = tar.getmember("rpc_linux_x64")
        if not member.isfile() or not 0 < member.size <= 64 * 1024 * 1024:
            raise VProError("Unexpected RPC archive member")
        binary = tar.extractfile(member).read()
    RPC.parent.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".intel-rpc-", dir=RPC.parent)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(binary)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(path, 0o755)
        # Never overwrite an existing operator-managed binary.
        os.link(path, RPC)
    finally:
        os.unlink(path)
    if rpc_version() != VERSION:
        raise VProError("Installed RPC did not report the pinned version")


def is_acm(state):
    return str(state).strip().lower() in {"admin control mode", "activated in admin control mode", "acm"}


def check(state, name):
    return state.get("checks", {}).get(name, {})


def passed(state, name):
    return check(state, name).get("status") == "pass"


def desired_features(state):
    redir = check(state, "redirection_service")
    return (passed(state, "sol_redirection") and passed(state, "kvm_redirection")
            and passed(state, "kvm_user_consent") and redir.get("status") == "pass"
            and "IDER is disabled" in redir.get("message", ""))


def validate_network(cfg, state):
    try:
        ip = ipaddress.IPv4Address(cfg["amt_ip"])
        network = ipaddress.IPv4Network("172.16.20.0/24")
        gateway = ipaddress.IPv4Address(cfg["gateway"])
        if (ip not in network or gateway not in network or ip == gateway
                or ip in (network.network_address, network.broadcast_address)
                or str(ip) in cfg["os_ips"] or str(ip) == state.get("os_ip")):
            raise ValueError
        if gateway in (network.network_address, network.broadcast_address):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise VProError("Specify a reserved, separate AMT IPv4 address and gateway in the homelab subnet")
    if not isinstance(state.get("dhcp"), bool) or not state.get("amt_ip"):
        raise VProError("AMT wired configuration is unreadable; inspect firmware before changing network")
    drift = state.get("amt_ip") != str(ip) or state.get("dhcp") is not False
    if drift and cfg.get("apply"):
        if not cfg.get("network_apply"):
            raise VProError("AMT IP/DHCP differs; reserve the IP and explicitly approve network changes")
        try:
            dns = ipaddress.IPv4Address(cfg["dns"])
            if dns.is_unspecified or dns.is_multicast or dns.is_loopback:
                raise ValueError
        except (KeyError, ValueError):
            raise VProError("Specify a reachable AMT DNS IPv4 address")
    return drift


def rpc_change(args, password):
    result = run([RPC, "--no-color", *args], password, timeout=150)
    if result is None or result.returncode != 0:
        raise VProError(f"RPC {args[1]} failed or timed out; inspect locally before retrying")


def configure(cfg, result):
    apply = cfg.get("apply") is True
    password = cfg.get("password", "")
    state = inventory(password)
    result["before"] = state
    if not state["mei"]:
        raise VProError("MEI device unavailable; verify Intel AMT/MEI in BIOS and Linux (no automatic module changes)")
    if state["rpc"] != VERSION:
        if RPC.exists() or RPC.is_symlink():
            raise VProError("Existing RPC is untrusted or version differs; review manually")
        result["planned"].append("Install checksum-pinned RPC v" + VERSION)
        if not apply:
            result["outcome"] = "plan_requires_rpc"
            return
        install_rpc()
        result["changed"].append("Installed RPC")
        state = inventory(password)
    if not is_acm(state["mode"]):
        result["outcome"] = "manual_acm_required"
        result["after"] = state
        return
    if not cfg.get("amt_ip"):
        raise VProError("Set the reserved AMT IP for this single node")
    network_drift = validate_network(cfg, state)
    if not passed(state, "wsman_session"):
        raise VProError("Local WSMAN state unreadable; validate AMT credentials and firmware")
    if state["tls"] not in {"Server", "None", "ServerAndNonTLS"}:
        raise VProError("TLS state unknown or mutual TLS; do not overwrite existing security policy")
    if not passed(state, "amt_connection_mode") or "Direct" not in check(state, "amt_connection_mode").get("message", ""):
        raise VProError("Direct management mode not confirmed; review existing remote-access policy")
    if len(state["sol_ttys"]) != 1:
        raise VProError("Expected exactly one Intel CSME serial tty; inspect PCI/tty state")
    tty = state["sol_ttys"][0]
    features_drift = not desired_features(state)
    # A missing/unknown readback is not proof of drift. Refuse rather than write blindly.
    for name in ("redirection_service", "sol_redirection", "kvm_redirection", "kvm_user_consent"):
        if check(state, name).get("status") not in {"pass", "warn", "fail"}:
            raise VProError("AMT feature state not verified; inspect local RPC status")
    tls_drift = state["tls"] != "Server"
    getty_drift = state["getty"] != {"enabled": "enabled", "active": "active"}
    for condition, step in ((network_drift, "Configure static AMT IPv4"),
                            (tls_drift, "Configure TLS Server"),
                            (features_drift, "Enable SOL/KVM, disable IDER, set consent None"),
                            (getty_drift, f"Enable serial-getty@{tty}.service")):
        if condition:
            result["planned"].append(step)
    if not apply:
        result["outcome"] = "plan"
        return
    if not password:
        raise VProError("Supply the node-specific AMT password through a secret environment variable")
    if network_drift:
        rpc_change(["configure", "wired", "--ipaddress", cfg["amt_ip"], "--subnetmask",
                    "255.255.255.0", "--gateway", cfg["gateway"], "--primarydns", cfg["dns"]], password)
        result["changed"].append("Configured AMT IPv4")
    if tls_drift:
        rpc_change(["configure", "tls", "--mode", "Server"], password)
        result["changed"].append("Configured TLS Server")
    if features_drift:
        rpc_change(["configure", "amtfeatures", "--kvm", "--sol", "--userConsent", "none"], password)
        result["changed"].append("Configured SOL/KVM and consent")
    if getty_drift:
        command = run(["systemctl", "enable", "--now", f"serial-getty@{tty}.service"])
        if command is None or command.returncode:
            raise VProError("Unable to enable the SOL serial getty")
        result["changed"].append("Enabled SOL getty")
    after = inventory(password)
    result["after"] = after
    if (not is_acm(after["mode"]) or after["amt_ip"] != cfg["amt_ip"]
            or after["dhcp"] is not False or after["tls"] != "Server"
            or not desired_features(after)
            or after["getty"] != {"enabled": "enabled", "active": "active"}):
        raise VProError("Read-back did not confirm desired state; test with the Synology DMT console before retrying")
    result["outcome"] = "locally_configured_external_test_required"


def main():
    result = {"changed": [], "planned": [], "outcome": "unknown"}
    try:
        cfg = json.load(sys.stdin)
        if os.geteuid() != 0:
            raise VProError("Root privileges required")
        if cfg.get("action") == "inventory":
            result["inventory"] = inventory(cfg.get("password", ""))
            result["outcome"] = "inventory"
        elif cfg.get("action") == "configure":
            configure(cfg, result)
        else:
            raise VProError("Unknown action")
    except VProError as exc:
        result["outcome"] = "error"
        result["error"] = str(exc)
    except Exception as exc:
        # Never print an exception containing a secret-bearing request or subprocess args.
        result["outcome"] = "error"
        result["error"] = f"Unexpected failure ({type(exc).__name__}); inspect locally"
    # Defense in depth: even a firmware-supplied diagnostic must not expose the input password.
    secret = cfg.get("password", "") if isinstance(locals().get("cfg"), dict) else ""
    def redact(value):
        if isinstance(value, str):
            return value.replace(secret, "[REDACTED]") if secret else value
        if isinstance(value, list):
            return [redact(x) for x in value]
        if isinstance(value, dict):
            return {k: redact(v) for k, v in value.items()}
        return value
    print("VPRO_RESULT_JSON:" + json.dumps(redact(result)))


if __name__ == "__main__":
    main()
