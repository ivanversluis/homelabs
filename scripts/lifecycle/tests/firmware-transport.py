"""Exercise Ansible raw framing, report rendering, and single-node plan gates."""
from pathlib import Path
import json
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
ANSIBLE = ROOT / "automation/ansible"
fixture = {"outcome": "ok", "maintenance_pending": False, "inventory": {
    "model": "HP Elite Mini 800 G9 Desktop PC", "bios": "U21 Ver. 02.19.00",
    "bios_date": "07/04/2025", "bios_compliance": "UPDATE REQUIRED",
    "kernel": "7.2.6", "microcode": "0x123", "uefi": True, "secure_boot": "unknown",
    "setup_mode": "unknown", "amt": {"version": "16.1.38", "build": "1", "status": "UPDATE REQUIRED"},
    "mei": [], "tpm": {"present": True, "generation": "2", "manufacturer": "",
    "vendor": "", "firmware_words": []}, "missing_tools": ["fwupdmgr"], "packages": [],
    "nvme": [], "scsi": [], "ethernet": [], "esrt": [],
    "fwupd": {"status": "NOT INSTALLED", "devices": [], "updates": []}}}
source = "import json; print('FIRMWARE_RESULT_JSON:' + json.dumps(" + repr(fixture) + "))"

with tempfile.TemporaryDirectory() as directory:
    directory = Path(directory)
    inventory = directory / "inventory.ini"
    inventory.write_text("[workers]\nk8s-worker01 ansible_connection=local\n"
                         "k8s-worker02 ansible_connection=local\n"
                         "[k8s_homelab:children]\nworkers\n")
    override = directory / "vars.json"
    override.write_text(json.dumps({"firmware_helper": source, "ansible_become": False}))
    report = directory / "report.txt"
    env = {k: v for k, v in os.environ.items() if not k.startswith("FIRMWARE_")}
    env["FIRMWARE_INVENTORY_REPORT_FILE"] = str(report)

    def execute(play, limit=None, success=True, expect=""):
        args = ["ansible-playbook", "-i", str(inventory), "-e", "@" + str(override),
                "playbooks/" + play]
        if limit:
            args += ["--limit", limit]
        p = subprocess.run(args, cwd=ANSIBLE, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=90)
        if (p.returncode == 0) != success or expect not in p.stdout:
            raise AssertionError(p.stdout)
        return p.stdout

    execute("100-firmware-inventory.yml")
    rendered = report.read_text()
    assert "k8s-worker01" in rendered and "k8s-worker02" in rendered
    assert "NOT INSTALLED" in rendered and "UPDATE REQUIRED" in rendered
    assert "\\n" not in rendered and "FIRMWARE_RESULT_JSON" not in rendered

    execute("101-firmware-upgrade.yml", "k8s-worker01", expect="Display approved target")
    execute("101-firmware-upgrade.yml", success=False, expect="Specify an exact node limit")

    # A deliberate mutation request lacking approvals must stop before collector.
    env["FIRMWARE_ACTION"] = "stage"
    env["FIRMWARE_APPLY"] = "yes"
    execute("101-firmware-upgrade.yml", "k8s-worker01", success=False,
            expect="Confirm independent console access")
    env.pop("FIRMWARE_ACTION")
    env.pop("FIRMWARE_APPLY")

    # Invalid framing fails without silently classifying inventory as current.
    override.write_text(json.dumps({"firmware_helper": "print('not a valid frame')", "ansible_become": False}))
    execute("100-firmware-inventory.yml", "k8s-worker01", success=False)
    assert "COLLECTION FAILED" in report.read_text()

print("Firmware raw transport, report and approval tests passed")
