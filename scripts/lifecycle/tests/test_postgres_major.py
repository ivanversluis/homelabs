import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parents[1] / "validate-postgres-major.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class PostgreSQLGuardTests(unittest.TestCase):
    def check(self, image):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "workloads").mkdir()
            (root / "workloads" / "test.yaml").write_text(f"image: {image}\n")
            return list(guard.violations(root))

    def test_patch_and_existing_tag_allowed(self):
        for image in ("postgres:16.16-alpine3.23", "docker.io/library/postgres:16-alpine", "'postgres:16.15'"):
            self.assertEqual(self.check(image), [])

    def test_major_or_missing_version_rejected(self):
        for image in ("postgres:18.3", "postgres:latest", "postgres", "postgres@sha256:abc"):
            self.assertTrue(self.check(image))

    def test_unrelated_image_ignored(self):
        self.assertEqual(self.check("example/postgres-exporter:18"), [])


if __name__ == "__main__":
    unittest.main()
