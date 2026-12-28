"""Offline gate tests; all plan contents are synthetic."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

BOOTSTRAP = Path(__file__).resolve().parents[1]
SCRIPT = BOOTSTRAP / "guard-access-detach-plan.py"
spec = importlib.util.spec_from_file_location("access_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def plan():
    return {
        "format_version": "1.2", "complete": True, "errored": False,
        "applyable": True, "resource_changes": [
            {"address": address, "mode": "managed", "type": guard.ACCESS_KIND,
             "change": {"actions": ["forget"], "before": {"secret": "SYNTHETIC_PRIVATE"}}}
            for address in sorted(guard.EXPECTED)
        ],
        "output_changes": {"existing": {"actions": ["no-op"]}},
    }


class AccessDetachGuardTests(unittest.TestCase):
    def test_exact_detachments(self):
        value = plan()
        value["resource_changes"].append({"address": "example.other", "mode": "managed",
            "type": "terraform_data", "change": {"actions": ["no-op"]}})
        self.assertEqual(guard.check(value), 2)

    def test_noop_after_detach(self):
        value = plan()
        value["resource_changes"] = []
        value["applyable"] = False
        self.assertEqual(guard.check(value), 0)

    def test_block_partial_or_unknown(self):
        value = plan()
        value["resource_changes"].pop()
        with self.assertRaises(guard.UnsafePlan):
            guard.check(value)
        value = plan()
        value["resource_changes"][0]["address"] = "module.unexpected.example[0]"
        with self.assertRaises(guard.UnsafePlan):
            guard.check(value)

    def test_block_any_mutation_or_deferred_read(self):
        for actions in (["create"], ["update"], ["delete"], ["delete", "create"],
                        ["forget", "create"], ["read"]):
            with self.subTest(actions=actions):
                value = plan()
                value["resource_changes"].append({"address": "example.other", "mode": "managed",
                    "type": "terraform_data", "change": {"actions": actions}})
                with self.assertRaises(guard.UnsafePlan):
                    guard.check(value)

    def test_block_incomplete_drift_actions_import_move_and_output_changes(self):
        variations = [
            {"complete": False}, {"errored": True}, {"applyable": False},
            {"deferred_changes": [{}]}, {"resource_drift": [{}]},
            {"action_invocations": [{}]}, {"output_changes": {"x": {"actions": ["update"]}}},
        ]
        for change in variations:
            with self.subTest(change=change):
                value = plan()
                value.update(change)
                with self.assertRaises(guard.UnsafePlan):
                    guard.check(value)
        for key in ("importing",):
            value = plan()
            value["resource_changes"][0]["change"][key] = {"id": "SYNTHETIC_PRIVATE"}
            with self.assertRaises(guard.UnsafePlan):
                guard.check(value)
        value = plan()
        value["resource_changes"][0]["previous_address"] = "example.old"
        with self.assertRaises(guard.UnsafePlan):
            guard.check(value)

    def test_redacted_cli(self):
        for value in (plan(), {"secret": "SYNTHETIC_PRIVATE"}):
            result = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(value),
                                    text=True, capture_output=True, check=False)
            self.assertNotIn("SYNTHETIC_PRIVATE", result.stdout + result.stderr)
            self.assertNotIn("module.", result.stdout + result.stderr)
            self.assertIn(result.returncode, (0, 2))

    def test_no_access_writers_and_all_removals_non_destructive(self):
        root = BOOTSTRAP.parent
        for path in root.rglob("*.tf"):
            source = path.read_text()
            self.assertIsNone(re.search(r'^\s*resource\s+"cloudflare_zero_trust_access_', source, re.M),
                              str(path.relative_to(root)))
        expected = {
            "modules/cloudflare-published-app/main.tf": [
                "cloudflare_zero_trust_access_application.app",
                "cloudflare_zero_trust_access_application.app_managed"],
            "deployments/gatus/main.tf": [
                "cloudflare_zero_trust_access_policy.allow_gatus_service_token",
                "cloudflare_zero_trust_access_service_token.gatus"],
        }
        for file, addresses in expected.items():
            source = (root / file).read_text()
            for address in addresses:
                pattern = r"removed\s*\{\s*from\s*=\s*" + re.escape(address)
                pattern += r"\s*lifecycle\s*\{\s*destroy\s*=\s*false\s*\}\s*\}"
                self.assertRegex(source, pattern)


if __name__ == "__main__":
    unittest.main()
