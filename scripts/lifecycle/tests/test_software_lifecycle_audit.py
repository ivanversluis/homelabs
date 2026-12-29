import datetime as dt
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("audit", Path(__file__).resolve().parents[1] / "software-lifecycle-audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditTests(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(audit.version("16.16-alpine3.24"), (16, 16, 0))
        self.assertEqual(audit.version("v26.12.2"), (26, 12, 2))
        self.assertIsNone(audit.version("sha-1234"))

    def test_pg_policy(self):
        self.assertEqual(audit.postgres_current("<tr><td>16</td><td>16.16</td><td>Yes</td></tr>", 16), ("16.16", True))

    def test_eol_and_missing_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "platform").mkdir()
            (root / "platform/test.yaml").write_text("spec:\n  containers:\n    - name: test\n      image: grafana/promtail:3.6.11\n")
            e = {"id": "test", "path": "platform/test.yaml", "container": "test", "eol": "2026-03-02",
                 "reference": "https://grafana.com", "kind": "DaemonSet", "name": "test", "namespace": "observability"}
            report = audit.audit(root, [e], dt.date(2026, 12, 29), offline=True, live={"items": []})
            row = report["results"][0]
            self.assertEqual(row["support_status"], "eol")
            self.assertEqual(row["runtime_status"], "missing")
            self.assertEqual(row["release_status"], "not-checked")
            self.assertEqual(report["coverage"]["direct_image_references"], 1)

    def test_drift(self):
        entry = {"container": "test", "kind": "Deployment", "namespace": "test", "name": "test"}
        live = {"items": [{"kind": "Deployment", "metadata": {"namespace": "test", "name": "test"},
                           "spec": {"template": {"spec": {"containers": [{"name": "test", "image": "test:1.0"}]}}}}]}
        self.assertEqual(audit.runtime(entry, "test:2.0", live), "desired-drift")


if __name__ == "__main__":
    unittest.main()
