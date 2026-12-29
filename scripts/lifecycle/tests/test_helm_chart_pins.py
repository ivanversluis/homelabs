import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("pins", Path(__file__).resolve().parents[1] / "collect-helm-chart-pins.py")
pins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pins)


def fixture():
    items = []
    for (ns, name), (_, prefix) in pins.TARGETS.items():
        version = prefix + ("2.3" if prefix.count(".") == 1 else "3")
        items.append({"metadata": {"namespace": ns, "name": name, "generation": 2},
                      "status": {"observedGeneration": 2, "lastAttemptedRevision": version,
                                 "conditions": [{"type": "Ready", "status": "True"}],
                                 "history": [{"chartVersion": version, "status": "deployed"}]}})
    return {"items": items}


class PinTests(unittest.TestCase):
    def test_healthy(self):
        self.assertEqual(len(pins.collect(fixture())), len(pins.TARGETS))

    def test_unhealthy(self):
        data = fixture()
        data["items"][0]["status"]["conditions"][0]["status"] = "False"
        with self.assertRaises(ValueError):
            pins.collect(data)

    def test_stale(self):
        data = fixture()
        data["items"][0]["metadata"]["generation"] = 3
        with self.assertRaises(ValueError):
            pins.collect(data)

    def test_attempted_revision_mismatch(self):
        data = fixture()
        data["items"][0]["status"]["lastAttemptedRevision"] = "99.0.0"
        with self.assertRaises(ValueError):
            pins.collect(data)


if __name__ == "__main__":
    unittest.main()
