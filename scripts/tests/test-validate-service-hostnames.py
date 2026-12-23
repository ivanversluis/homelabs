#!/usr/bin/env python3
"""Exercise the hostname guard against current tracked files and mutations."""
import importlib.util
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("hostname_guard", ROOT / "scripts/validate-service-hostnames.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class HostnameContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in {guard.CONTRACT, *(item[0] for item in guard.checks(ROOT))}:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def test_baseline(self):
        self.assertEqual(guard.validate(self.root), [])

    def test_every_consumer_fails_when_changed_or_duplicated(self):
        for path, label, pattern in guard.checks(self.root):
            with self.subTest(path=path, label=label):
                file = self.root / path
                original = file.read_text()
                match = re.search(pattern, original, re.M)
                self.assertIsNotNone(match)
                try:
                    file.write_text(original[:match.start()] + "\n# removed reference\n" + original[match.end():])
                    self.assertTrue(any(label in error for error in guard.validate(self.root)))
                    file.write_text(original + "\n" + match.group() + "\n")
                    self.assertTrue(any(label in error for error in guard.validate(self.root)))
                finally:
                    file.write_text(original)

    def test_contract_rename_requires_consumers_to_change(self):
        file = self.root / guard.CONTRACT
        data = json.loads(file.read_text())
        data["services"]["argocd"]["subdomain"] = "argocd-new"
        file.write_text(json.dumps(data))
        errors = guard.validate(self.root)
        for label in ("global domain", "redirect URI", "public route", "navigation link", "hostname inventory"):
            self.assertTrue(any(label in error for error in errors))

    def test_domain_not_allowed_in_label(self):
        file = self.root / guard.CONTRACT
        data = json.loads(file.read_text())
        data["services"]["argocd"]["subdomain"] = "argocd.example.invalid"
        file.write_text(json.dumps(data))
        self.assertTrue(guard.validate(self.root))


if __name__ == "__main__":
    unittest.main()
