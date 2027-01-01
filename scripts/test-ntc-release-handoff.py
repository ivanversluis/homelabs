#!/usr/bin/env python3
"""Synthetic release-handoff regression checks; no registry, GitHub or cluster calls."""
import importlib.util
import tempfile
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("handoff", Path(__file__).with_name("ntc-release-handoff.py"))
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


class HandoffTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for path in (handoff.WORKER, handoff.IMPORT):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((handoff.ROOT / path).read_text())
        self.run_data = {"databaseId": 42, "headBranch": "main", "event": "push",
                    "conclusion": "success", "headSha": "a" * 40,
                    "jobs": [{"name": n, "conclusion": "success"} for n in handoff.REQUIRED]}
        self.digest = "sha256:" + "b" * 64
        self.ref = handoff.IMAGE + ":v0.2.0-r42.1@" + self.digest
        self.manifest = {"source": "a" * 40, "version": "0.2.0", "workflow_run": "42",
                         "run_attempt": "1", "tag": "v0.2.0-r42.1",
                         "image": handoff.IMAGE + "@" + self.digest, "reference": self.ref}

    def test_validate_evidence(self):
        self.assertEqual(handoff.validate_release("42", self.run_data, self.manifest), self.ref)
        self.run_data["jobs"].pop()
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest)

    def test_mismatch_and_untrusted_branch(self):
        self.manifest["source"] = "0" * 40
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest)
        self.manifest["source"] = "a" * 40
        self.run_data["headBranch"] = "dev"
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest)

    def test_lean_amd64_promotion(self):
        tree = "c" * 40
        self.manifest.update(candidate_run="41", candidate_sha="d" * 40,
                             candidate_tree=tree, architectures=["amd64"])
        self.run_data["jobs"] = [{"name": n, "conclusion": "success"} for n in (
            "Delivery policy", "J4 - Publish approved tested multi-platform image",
            "J5 - GitOps handoff (record only)")]
        candidate = {"databaseId": 41, "headBranch": "dev", "event": "push",
                     "headSha": "d" * 40, "conclusion": "success",
                     "jobs": [{"name": n, "conclusion": "success"} for n in (
                         "J1 - Quality, tests and security", "J2/J3 - Verified candidate (amd64)")]}
        self.assertEqual(handoff.validate_release("42", self.run_data, self.manifest,
                                                  candidate, [tree, tree]), self.ref)
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest, candidate, [tree, "e" * 40])
        self.manifest["architectures"] = ["amd64", "arm64"]
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest, candidate, [tree, tree])

    def test_same_runner_merge_release_and_architecture_gate(self):
        tree = "c" * 40
        self.manifest.update(delivery="same-runner-reviewed-merge", candidate_run="42",
                             candidate_sha=self.manifest["source"], candidate_tree=tree, architectures=["amd64"])
        self.run_data["jobs"] = [{"name": n, "conclusion": "success"} for n in (
            "Delivery policy", "J1 - Quality, tests and security",
            "J2/J3/J4 - Verify and publish on main", "J5 - GitOps handoff (record only)")]
        job = self.run_data["jobs"][2]
        job["steps"] = [{"name": n, "conclusion": "success"} for n in (
            "Verify AMD64", "Verify reviewed merge before release build",
            "Publish exact verified local images and latest")]
        self.assertEqual(handoff.validate_release("42", self.run_data, self.manifest,
                                                  trees=[tree, tree]), self.ref)
        self.manifest["architectures"] = ["amd64", "arm64"]
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest, trees=[tree, tree])
        job["steps"].append({"name": "Verify optional ARM64", "conclusion": "success"})
        self.assertEqual(handoff.validate_release("42", self.run_data, self.manifest,
                                                  trees=[tree, tree]), self.ref)
        self.run_data["event"] = "schedule"
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest, trees=[tree, tree])
        self.run_data["event"] = "push"
        with self.assertRaises(ValueError):
            handoff.validate_release("42", self.run_data, self.manifest, trees=[tree, "e" * 40])

    def test_pin_and_activate(self):
        # Make this fixture independent of later approved version changes.
        worker, example, _ = handoff.inspect_manifests(self.root)
        (self.root / handoff.WORKER).write_text(handoff.REPLICAS.sub(
            "  replicas: 0", handoff.IMAGE_LINE.sub(lambda m: m[1] + handoff.PENDING, worker)))
        (self.root / handoff.IMPORT).write_text(
            handoff.IMAGE_LINE.sub(lambda m: m[1] + handoff.PENDING, example))
        handoff.apply(self.root, self.ref)
        self.assertEqual(handoff.inspect_manifests(self.root)[2], 0)
        handoff.apply(self.root, self.ref, activate=True)
        worker, example, replicas = handoff.inspect_manifests(self.root)
        self.assertEqual(replicas, 1)
        self.assertEqual(worker.count(self.ref), 2)
        self.assertEqual(example.count(self.ref), 1)
        (self.root / handoff.WORKER).write_text(worker.replace(self.ref, handoff.PENDING))
        with self.assertRaises(ValueError):
            handoff.inspect_manifests(self.root)


if __name__ == "__main__":
    unittest.main()
