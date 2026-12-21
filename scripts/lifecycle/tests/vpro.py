"""Offline vPro reconciler regression tests. No firmware or network requests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[3] / "automation/ansible/scripts/vpro.py"
spec = importlib.util.spec_from_file_location("vpro", source)
vpro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vpro)


def state():
    return {
        "mei": True, "rpc": "3.1.4", "mode": "activated in admin control mode",
        "amt_ip": "172.16.20.211", "os_ip": "172.16.20.201", "dhcp": False,
        "tls": "Server", "sol_ttys": ["ttyS4"],
        "getty": {"enabled": "enabled", "active": "active"},
        "checks": {
            "wsman_session": {"status": "pass"},
            "amt_connection_mode": {"status": "pass", "message": "AMT Connection Mode: Direct"},
            "redirection_service": {"status": "pass", "message": "SOL is enabled; IDER is disabled"},
            "sol_redirection": {"status": "pass"},
            "kvm_redirection": {"status": "pass"},
            "kvm_user_consent": {"status": "pass"},
        },
    }


def cfg(**kwargs):
    return dict({"apply": True, "password": "test-not-a-real-password",
                 "amt_ip": "172.16.20.211", "gateway": "172.16.20.254",
                 "dns": "172.16.20.254", "network_apply": False,
                 "os_ips": ["172.16.20.200", "172.16.20.201",
                            "172.16.20.202", "172.16.20.203"]}, **kwargs)


def result():
    return {"changed": [], "planned": [], "outcome": "unknown"}


class TestVPro(unittest.TestCase):
    def test_acm_required_no_changes(self):
        old = state()
        old["mode"] = "activated in client control mode"
        r = result()
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            vpro.configure(cfg(), r)
            self.assertEqual(r["outcome"], "manual_acm_required")
            change.assert_not_called()

    def test_idempotent(self):
        r = result()
        with patch.object(vpro, "inventory", return_value=state()), patch.object(vpro, "rpc_change") as change, patch.object(vpro, "run") as run:
            vpro.configure(cfg(), r)
            self.assertEqual(r["outcome"], "locally_configured_external_test_required")
            self.assertEqual(r["changed"], [])
            change.assert_not_called()
            run.assert_not_called()

    def test_feature_reconcile(self):
        old = state()
        old["checks"]["kvm_user_consent"] = {"status": "warn"}
        r = result()
        with patch.object(vpro, "inventory", side_effect=[old, state()]), patch.object(vpro, "rpc_change") as change:
            vpro.configure(cfg(), r)
            change.assert_called_once_with(["configure", "amtfeatures", "--kvm", "--sol", "--userConsent", "none"], cfg()["password"])
            self.assertEqual(r["changed"], ["Configured SOL/KVM and consent"])

    def test_plan_no_mutation(self):
        old = state()
        old["tls"] = "None"
        old["dhcp"] = True
        r = result()
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            vpro.configure(cfg(apply=False), r)
            self.assertIn("Configure TLS Server", r["planned"])
            self.assertIn("Configure static AMT IPv4", r["planned"])
            self.assertEqual(r["outcome"], "plan")
            change.assert_not_called()

    def test_network_opt_in_and_collisions(self):
        old = state()
        old["dhcp"] = True
        with self.assertRaisesRegex(vpro.VProError, "explicitly approve"):
            vpro.validate_network(cfg(), old)
        with self.assertRaisesRegex(vpro.VProError, "separate AMT"):
            vpro.validate_network(cfg(amt_ip="172.16.20.200"), old)
        with self.assertRaisesRegex(vpro.VProError, "DNS"):
            vpro.validate_network(cfg(network_apply=True, dns=""), old)
        self.assertTrue(vpro.validate_network(cfg(network_apply=True), old))

    def test_mutual_tls_refused(self):
        old = state()
        old["tls"] = "Mutual"
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            with self.assertRaisesRegex(vpro.VProError, "mutual TLS"):
                vpro.configure(cfg(), result())
            change.assert_not_called()

    def test_unverified_features_refused(self):
        old = state()
        old["checks"]["kvm_user_consent"] = {"status": "unavailable"}
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            with self.assertRaisesRegex(vpro.VProError, "not verified"):
                vpro.configure(cfg(), result())
            change.assert_not_called()

    def test_missing_password_refused(self):
        with patch.object(vpro, "inventory", return_value=state()), patch.object(vpro, "rpc_change") as change:
            with self.assertRaisesRegex(vpro.VProError, "node-specific AMT password"):
                vpro.configure(cfg(password=""), result())
            change.assert_not_called()

    def test_failed_listener_does_not_claim_readiness(self):
        old = state()
        old["checks"]["redirection_service"] = {"status": "fail", "message": "listener disabled"}
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            with self.assertRaisesRegex(vpro.VProError, "Read-back"):
                vpro.configure(cfg(), result())
            change.assert_called_once()

    def test_missing_rpc_plan(self):
        old = state()
        old["rpc"] = "missing/unusable"
        with tempfile.TemporaryDirectory() as td:
            with patch.object(vpro, "RPC", Path(td) / "missing"), patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "install_rpc") as install:
                r = result()
                vpro.configure(cfg(apply=False), r)
                self.assertEqual(r["outcome"], "plan_requires_rpc")
                install.assert_not_called()

    def test_multiple_serial_devices_refused(self):
        old = state()
        old["sol_ttys"] = ["ttyS4", "ttyS5"]
        with patch.object(vpro, "inventory", return_value=old), patch.object(vpro, "rpc_change") as change:
            with self.assertRaisesRegex(vpro.VProError, "exactly one"):
                vpro.configure(cfg(), result())
            change.assert_not_called()


if __name__ == "__main__":
    unittest.main()
