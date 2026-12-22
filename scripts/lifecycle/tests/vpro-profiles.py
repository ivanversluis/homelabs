"""Regression tests for the non-secret fleet settings accepted by both playbooks."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "automation/ansible/playbooks/filter_plugins/vpro_config.py"
SPEC = importlib.util.spec_from_file_location("vpro_config", PATH)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

HOSTS = ["k8s-master01", "k8s-worker01", "k8s-worker02", "k8s-worker03"]
OS_IPS = [f"172.16.20.{i}" for i in range(200, 204)]
REPO = {"defaults": {"gateway": "172.16.20.254"},
        "nodes": {HOSTS[0]: {"amt_ip": "172.16.20.100"}}}
FLEET = {"defaults": {"gateway": "172.16.20.254", "dns": "172.16.16.1"},
         "nodes": {host: {"amt_ip": f"172.16.20.{i}"} for i, host in enumerate(HOSTS, 100)}}


class ProfileTests(unittest.TestCase):
    def resolve(self, raw="", target=None, ip="", gateway="", dns=""):
        return MOD.resolve_profiles(REPO, raw, HOSTS, OS_IPS, target or HOSTS, ip, gateway, dns)

    def test_confirmed_repo_default(self):
        result = self.resolve()
        self.assertEqual(result["source"], "Git inventory")
        self.assertEqual(result["nodes"], {HOSTS[0]: {"amt_ip": "172.16.20.100",
                         "gateway": "172.16.20.254", "dns": ""}})

    def test_json_is_fleet_wide_and_can_override_defaults(self):
        fleet = json.loads(json.dumps(FLEET))
        fleet["nodes"][HOSTS[2]]["dns"] = "172.16.16.2"
        result = self.resolve(json.dumps(fleet), [HOSTS[2]])
        self.assertEqual(len(result["nodes"]), 4)
        self.assertEqual(result["nodes"][HOSTS[2]],
                         {"amt_ip": "172.16.20.102", "gateway": "172.16.20.254", "dns": "172.16.16.2"})
        self.assertEqual(result["nodes"][HOSTS[0]]["dns"], "172.16.16.1")

    def test_json_replaces_repo_no_unplanned_node_inheritance(self):
        result = self.resolve(json.dumps({"nodes": {HOSTS[1]: {"amt_ip": "172.16.20.101"}}}))
        self.assertNotIn(HOSTS[0], result["nodes"])

    def test_single_node_legacy_settings_still_work(self):
        result = self.resolve(target=[HOSTS[1]], ip="172.16.20.211", dns="172.16.16.1")
        self.assertEqual(result["nodes"][HOSTS[1]]["amt_ip"], "172.16.20.211")
        self.assertEqual(result["nodes"][HOSTS[0]]["amt_ip"], "172.16.20.100")

    def test_fleet_inventory_ignores_legacy_scalar(self):
        result = self.resolve(ip="172.16.20.211")
        self.assertIn("ignored", result["source"])
        self.assertEqual(result["nodes"][HOSTS[0]]["amt_ip"], "172.16.20.100")
        self.assertNotIn(HOSTS[1], result["nodes"])

    def test_legacy_and_json_cannot_mix(self):
        self.assertIn("Remove legacy", self.resolve(json.dumps(FLEET), ip="172.16.20.100")["error"])

    def test_json_invalid_and_duplicate_keys(self):
        self.assertIn("not valid JSON", self.resolve('{"bad":')["error"])
        self.assertIn("Duplicate key", self.resolve('{"nodes":{},"nodes":{}}')["error"])

    def test_unknown_node_and_secrets_rejected(self):
        self.assertIn("known homelab", self.resolve('{"nodes":{"typo":{"amt_ip":"172.16.20.100"}}}')["error"])
        secret = "fixture-secret-not-for-logs"
        result = self.resolve(json.dumps({"nodes": {HOSTS[0]: {"amt_ip": "172.16.20.100", "password": secret}}}))
        self.assertIn("no credentials", result["error"])
        self.assertNotIn(secret, json.dumps(result))

    def test_address_collision_between_nodes(self):
        result = self.resolve(json.dumps({"nodes": {host: {"amt_ip": "172.16.20.100"} for host in HOSTS}}))
        self.assertIn("Duplicate AMT IPv4", result["error"])

    def test_addresses_must_not_collide_with_os_or_gateway(self):
        for addr in ["172.16.20.200", "172.16.20.254", "172.16.20.0", "172.16.20.255", "192.168.1.1"]:
            with self.subTest(addr=addr):
                self.assertIn("error", self.resolve(json.dumps({"nodes": {HOSTS[1]: {"amt_ip": addr}}})))

    def test_invalid_dns_and_gateway(self):
        for defaults in [{"dns": "not-an-ip"}, {"dns": "127.0.0.1"}, {"gateway": "192.168.0.1"}]:
            with self.subTest(defaults=defaults):
                self.assertIn("error", self.resolve(json.dumps({"defaults": defaults, "nodes": FLEET["nodes"]})))

    def test_missing_ip_in_node_profile(self):
        self.assertIn("requires amt_ip", self.resolve(json.dumps({"nodes": {HOSTS[0]: {"dns": "1.1.1.1"}}}))["error"])


if __name__ == "__main__":
    unittest.main()
