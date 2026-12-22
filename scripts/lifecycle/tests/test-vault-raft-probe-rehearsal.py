#!/usr/bin/env python3
"""Offline regression tests for the measurement and manifest-validation gates."""
import argparse
import importlib.util
import json
import tempfile
from unittest.mock import patch
import yaml
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "vault-raft-probe-rehearsal.py"
spec = importlib.util.spec_from_file_location("probe", path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def sample(case="fresh-pvc", duration=72.1):
    return {
        "case": case,
        "container_to_health_seconds": duration,
        "container_to_ready_seconds": duration + 20,
        "max_liveness_response_seconds": 0.4,
        "sealed_liveness_http": 204,
        "sealed_readiness_http": 501 if case == "fresh-pvc" else 503,
        "sealed_samples": 3,
        "unexpected_restarts": 0,
        "post_start_failures": 0,
    }


def manifest(delay=105):
    return {
        "kind": "StatefulSet", "metadata": {"name": "vault"},
        "spec": {
            "replicas": 3, "updateStrategy": {"type": "OnDelete"},
            "volumeClaimTemplates": [{
                "metadata": {"name": "data"}, "spec": {
                    "storageClassName": "longhorn-worker",
                    "accessModes": ["ReadWriteOnce"],
                    "resources": {"requests": {"storage": "10Gi"}},
                },
            }],
            "template": {"spec": {"containers": [{
                "name": "vault", "image": "hashicorp/vault:2.0.4",
                "livenessProbe": {
                    "httpGet": {"path": probe.LIVE_PATH, "port": 8200, "scheme": "HTTP"},
                    "initialDelaySeconds": delay, "timeoutSeconds": 3,
                    "periodSeconds": 5, "failureThreshold": 2, "successThreshold": 1,
                },
                "readinessProbe": {
                    "httpGet": {"path": probe.READY_PATH, "port": 8200, "scheme": "HTTP"},
                },
            }]}},
        },
    }


class ProbeTest(unittest.TestCase):
    def test_trial_and_complete_matrix(self):
        self.assertEqual(probe.derive_delay([sample()], 30, 180, 60, 3, True), 103)
        samples = [sample(case, 120 if case == "leader-restart" else 70) for case in probe.CASES]
        self.assertEqual(probe.derive_delay(samples, 30, 180, 60, 3, False), 150)
        self.assertEqual(probe.derive_delay([sample(duration=10)], 30, 180, 60, 3, True), 90)

    def test_requires_evidence_and_respects_cap(self):
        for samples, margin, cap, trial in (
            ([], 30, 180, True), ([sample()], 30, 100, True),
            ([sample()], 30, 180, False), ([sample()], 0, 180, True),
        ):
            with self.subTest(samples=samples, margin=margin, cap=cap, trial=trial):
                with self.assertRaises(probe.RehearsalError):
                    probe.derive_delay(samples, margin, cap, 60, 3, trial)

    def test_failed_or_slow_measurements_are_rejected(self):
        for key, value in (
            ("unexpected_restarts", 1), ("post_start_failures", 1),
            ("sealed_liveness_http", 503), ("sealed_readiness_http", 200),
            ("max_liveness_response_seconds", 3), ("container_to_health_seconds", float("nan")),
            ("sealed_samples", 0), ("case", "unknown"),
        ):
            with self.subTest(key=key):
                item = sample()
                item[key] = value
                with self.assertRaises(probe.RehearsalError):
                    probe.derive_delay([item], 30, 180, 60, 3, True)

    def test_render_guard(self):
        self.assertEqual(probe.verify_render([manifest()], 105)["name"], "vault")
        for mutation in (
            lambda d: d["spec"].update(replicas=2),
            lambda d: d["spec"]["updateStrategy"].update(type="RollingUpdate"),
            lambda d: d["spec"]["volumeClaimTemplates"][0]["spec"].update(storageClassName="unexpected"),
            lambda d: d["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"].update(path=probe.LIVE_PATH),
            lambda d: d["spec"]["template"]["spec"]["containers"][0]["livenessProbe"].update(initialDelaySeconds=60),
            lambda d: d["spec"]["template"]["spec"]["containers"][0].update(startupProbe={}),
        ):
            with self.subTest(mutation=mutation):
                doc = manifest()
                mutation(doc)
                with self.assertRaises(probe.RehearsalError):
                    probe.verify_render([doc], 105)
        with self.assertRaises(probe.RehearsalError):
            probe.verify_render([manifest(), {"kind": "ClusterRoleBinding"}], 105)


    def test_prepare_preserves_current_release_and_rejects_unrelated_change(self):
        candidate = yaml.safe_load(probe.CANDIDATE.read_text())["spec"]["values"]
        candidate["server"]["authDelegator"] = {"enabled": False}
        candidate["server"]["livenessProbe"]["enabled"] = False
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            current = directory / "current.yaml"
            current.write_text(yaml.safe_dump(candidate))
            data = directory / "sample.json"
            data.write_text(json.dumps(sample()))

            def fake_helm(argv, _timeout=30):
                if argv[1] == "show":
                    return "name: vault\nversion: 0.34.1\nappVersion: 2.0.4\n"
                server = yaml.safe_load(Path(argv[-1]).read_text())["server"]
                live = server["livenessProbe"]
                d = manifest(live["initialDelaySeconds"])
                container = d["spec"]["template"]["spec"]["containers"][0]
                if not live["enabled"]:
                    del container["livenessProbe"]
                return yaml.safe_dump(d)

            args = argparse.Namespace(chart=directory / "vault.tgz", current_values=current,
                                      sample=[data], margin_seconds=30, max_grace_seconds=180,
                                      trial=True, output=directory / "result")
            with patch.object(probe, "run", fake_helm):
                probe.prepare(args)
            self.assertTrue((args.output / "RENDER-VALIDATED").is_file())
            after = yaml.safe_load((args.output / "probe-trial-values.yaml").read_text())
            self.assertEqual(after["server"]["livenessProbe"]["initialDelaySeconds"], 103)
            self.assertTrue(after["server"]["livenessProbe"]["enabled"])
            for key, value in candidate["server"].items():
                if key != "livenessProbe":
                    self.assertEqual(after["server"][key], value)

            def drifting_helm(argv, _timeout=30):
                original = fake_helm(argv)
                if argv[1] == "template" and "probe-trial-values" in argv[-1]:
                    d = yaml.safe_load(original)
                    d["spec"]["template"]["metadata"] = {"annotations": {"unexpected": "drift"}}
                    return yaml.safe_dump(d)
                return original

            args.output = directory / "drift"
            with patch.object(probe, "run", drifting_helm):
                with self.assertRaises(probe.RehearsalError):
                    probe.prepare(args)
            self.assertFalse((args.output / "RENDER-VALIDATED").exists())

if __name__ == "__main__":
    unittest.main()
