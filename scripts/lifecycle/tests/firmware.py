"""Offline unit tests: no network or hardware writes."""
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[3] / "automation/ansible/scripts/firmware.py"
spec = spec_from_file_location("firmware", source)
fw = module_from_spec(spec)
spec.loader.exec_module(fw)
ID = "a" * 40
HASH = "b" * 64
CFG = {"device": ID, "version": "02.24.01", "sha256": HASH}


def fixture():
    dev = {"DeviceId": ID, "Name": "System Firmware", "Version": "02.19.00",
           "Flags": ["updatable"], "Release": [
               {"Version": "02.24.01", "Urgency": "critical", "RemoteId": "lvfs",
                "Checksum": [HASH], "Locations": ["https://cdn.fwupd.org/a.cab"]}]}
    updates = fw.devices_from({"Devices": [dev]})
    return {"model": "HP Elite Mini 800 G9 Desktop PC", "bios": "U21 Ver. 02.19.00",
            "fwupd": {"status": "UPDATES AVAILABLE", "devices": updates, "updates": updates}}


class TestFirmware(unittest.TestCase):
    def test_baselines(self):
        self.assertEqual(fw.compare_floor("U21 Ver. 02.15.20", fw.BIOS_FLOOR), "UPDATE REQUIRED")
        self.assertEqual(fw.compare_floor("U21 Ver. 02.24.01", fw.BIOS_FLOOR), "MEETS BASELINE")
        self.assertEqual(fw.compare_floor("", fw.BIOS_FLOOR), "UNKNOWN")
        self.assertEqual(fw.compare_floor("16.1.38", fw.ME_FLOOR), "UPDATE REQUIRED")

    def test_exact_release(self):
        self.assertEqual(fw.select_release(fixture(), CFG)[3], HASH)
        for override in [{"device": "all"}, {"version": "02.23.00"}, {"sha256": "f" * 64}]:
            with self.assertRaises(fw.FirmwareError):
                fw.select_release(fixture(), {**CFG, **override})

    def test_reject_older_bios_and_testing_remote(self):
        info = fixture()
        info["fwupd"]["updates"][0]["releases"][0]["version"] = "02.23.00"
        with self.assertRaises(fw.FirmwareError):
            fw.select_release(info, {**CFG, "version": "02.23.00"})
        info = fixture()
        info["fwupd"]["updates"][0]["releases"][0]["remote"] = "lvfs-testing"
        with self.assertRaises(fw.FirmwareError):
            fw.select_release(info, CFG)

    def test_missing_and_failed_tool_are_not_current(self):
        with patch.object(fw.shutil, "which", return_value=None):
            self.assertEqual(fw.fwupd_data()["status"], "NOT INSTALLED")
        with patch.object(fw.shutil, "which", return_value="/usr/bin/fwupdmgr"),                 patch.object(fw, "json_command", return_value=(0, {"Devices": []})),                 patch.object(fw, "run", return_value=(1, "", "")):
            self.assertIn("REFRESH FAILED", fw.fwupd_data()["status"])

    def test_pending_update_blocks_new_flash(self):
        info = fixture()
        info["fwupd"]["devices"][0]["status"] = "needs-reboot"
        with self.assertRaises(fw.FirmwareError):
            fw.select_release(info, CFG)

    def test_reboot_capability_is_not_pending(self):
        info = fixture()
        info["fwupd"]["devices"][0]["flags"].append("needs-reboot")
        self.assertEqual(fw.select_release(info, CFG)[3], HASH)

    def test_manual_bios_marker_and_readback(self):
        with tempfile.TemporaryDirectory() as d,                 patch.object(fw, "MARKER", Path(d) / "marker.json"),                 patch.object(fw, "boot_id", return_value="old"):
            info = fixture()
            marker = fw.prepare_marker({"version": "02.24.01"}, info, "bios")
            fw.write_marker(marker, create=True)
            with self.assertRaises(fw.FirmwareError):
                fw.prepare_marker({"version": "02.24.01"}, info, "bios")
            with self.assertRaises(fw.FirmwareError):
                fw.verify(info)
            marker["state"] = "manual_ready"
            fw.write_marker(marker)
            info["bios"] = "U21 Ver. 02.24.01"
            with patch.object(fw, "boot_id", return_value="new"):
                self.assertEqual(fw.verify(info)["version"], "02.24.01")

    def test_lvfs_stage_and_readback(self):
        with tempfile.TemporaryDirectory() as d,                 patch.object(fw, "MARKER", Path(d) / "marker.json"),                 patch.object(fw, "boot_id", return_value="old"),                 patch.object(fw, "download", return_value=Path(d) / "approved.cab"),                 patch.object(fw, "run", return_value=(0, "", "")) as run:
            info = fixture()
            marker = fw.prepare_marker(CFG, info, "lvfs")
            fw.write_marker(marker, create=True)
            self.assertEqual(fw.stage(CFG, info)["state"], "awaiting_reboot")
            call = run.call_args.args[0]
            self.assertIn("local-install", call)
            self.assertEqual(call[-1], ID)
            for unsafe in ("--force", "--allow-older", "--no-safety-check", "--disable-ssl-strict"):
                self.assertNotIn(unsafe, call)
            with self.assertRaises(fw.FirmwareError):
                fw.verify(info)
            info["fwupd"]["devices"][0]["version"] = CFG["version"]
            with patch.object(fw, "boot_id", return_value="new"):
                self.assertEqual(fw.verify(info)["state"], "awaiting_reboot")

    def test_failed_flash_keeps_marker(self):
        with tempfile.TemporaryDirectory() as d,                 patch.object(fw, "MARKER", Path(d) / "marker.json"),                 patch.object(fw, "boot_id", return_value="old"),                 patch.object(fw, "download", return_value=Path(d) / "approved.cab"),                 patch.object(fw, "run", return_value=(1, "", "")):
            info = fixture()
            fw.write_marker(fw.prepare_marker(CFG, info, "lvfs"), create=True)
            with self.assertRaises(fw.FirmwareError):
                fw.stage(CFG, info)
            self.assertEqual(fw.load_marker()["state"], "in_progress")

    def test_missing_or_unexpected_json(self):
        self.assertIsNone(fw.devices_from({"Unexpected": []}))
        self.assertEqual(fw.devices_from({"Devices": []}), [])
        self.assertEqual(fw.clean("bad\x1b[31m\nline"), "bad [31m line")


if __name__ == "__main__":
    unittest.main()
