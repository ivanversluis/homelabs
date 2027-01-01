#!/usr/bin/env python3
"""Verify approved NTC release evidence and update all three GitOps image references."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPO = "ivanversluis/network-telemetry-collector"
IMAGE = "ghcr.io/" + REPO
WORKER = Path("services/telemetry/ntc/worker/ntc-worker-deployment.yaml")
IMPORT = Path("services/telemetry/ntc/maintenance/ntc-import-job.example.yaml")
PENDING = IMAGE + ":v0.2.0"
PINNED = re.compile(re.escape(IMAGE) + r":v\d+\.\d+\.\d+-r\d+\.\d+@sha256:[0-9a-f]{64}")
IMAGE_LINE = re.compile(r"^(\s*image: )(" + re.escape(IMAGE) + r"[^\s]+)$", re.MULTILINE)
REPLICAS = re.compile(r"^  replicas: ([01])$", re.MULTILINE)
SUSPENDED = re.compile(r"^  suspend: true$", re.MULTILINE)
REQUIRED = {
    "J1 - Code quality and types", "J1 - Unit tests", "J1 - Security audit",
    "J2 - Build candidate (amd64)", "J2 - Build candidate (arm64)",
    "J2 - Scan candidate (amd64)", "J2 - Scan candidate (arm64)",
    "J3 - Integration (amd64)", "J3 - Integration (arm64)",
    "J4 - Publish approved tested multi-platform image", "J5 - GitOps handoff (record only)",
}


def inspect_manifests(root):
    worker, example = ((root / path).read_text() for path in (WORKER, IMPORT))
    matches = REPLICAS.findall(worker)
    if len(matches) != 1 or len(SUSPENDED.findall(example)) != 1:
        raise ValueError("Expected single worker replica field and suspended import example")
    refs = [m[1] for m in IMAGE_LINE.findall(worker)]
    imports = [m[1] for m in IMAGE_LINE.findall(example)]
    if len(refs) != 2 or len(imports) != 1 or len(set(refs + imports)) != 1:
        raise ValueError("All three NTC references must be identical")
    reference = refs[0]
    if not PINNED.fullmatch(reference) and not (matches[0] == "0" and reference == PENDING):
        raise ValueError("Active NTC must use an identical approved build tag and digest")
    return worker, example, int(matches[0])


def validate_release(run_id, run, manifest, candidate=None, trees=None):
    if (str(run.get("databaseId")) != run_id or run.get("headBranch") != "main"
            or run.get("event") not in {"push", "schedule", "workflow_dispatch"}
            or run.get("conclusion") != "success"):
        raise ValueError("Run must be a successful trusted main release")
    successes = {job["name"] for job in run.get("jobs", []) if job.get("conclusion") == "success"}
    if manifest.get("delivery") == "same-runner-reviewed-merge":
        release_gates = {"Delivery policy", "J1 - Quality, tests and security",
                         "J2/J3/J4 - Verify and publish on main", "J5 - GitOps handoff (record only)"}
        archs = manifest.get("architectures")
        if (run.get("event") != "push" or archs not in (["amd64"], ["amd64", "arm64"])
                or not release_gates <= successes or manifest.get("candidate_run") != run_id
                or manifest.get("candidate_sha") != run.get("headSha")
                or not re.fullmatch(r"[0-9a-f]{40}", manifest.get("candidate_tree", ""))
                or trees != [manifest["candidate_tree"], manifest["candidate_tree"]]):
            raise ValueError("Same-runner main release gates or source tree not matched")
        release_job = next(job for job in run["jobs"] if job["name"] == "J2/J3/J4 - Verify and publish on main")
        step_names = {step["name"] for step in release_job.get("steps", []) if step.get("conclusion") == "success"}
        required_steps = {"Verify AMD64", "Verify reviewed merge before release build",
                          "Publish exact verified local images and latest"}
        if "arm64" in archs:
            required_steps.add("Verify optional ARM64")
        if not required_steps <= step_names:
            raise ValueError("Selected architecture verification or publication step missing")
    elif "candidate_run" in manifest:
        release_gates = {"Delivery policy", "J4 - Publish approved tested multi-platform image",
                         "J5 - GitOps handoff (record only)"}
        archs = manifest.get("architectures")
        if archs not in (["amd64"], ["amd64", "arm64"]) or not release_gates <= successes:
            raise ValueError("Missing selected architectures or successful promotion gates")
        if not candidate or not trees:
            raise ValueError("Missing trusted candidate run and Git tree proof")
        if (str(candidate.get("databaseId")) != manifest["candidate_run"]
                or candidate.get("headBranch") not in {"dev", "main"}
                or candidate.get("event") not in {"push", "schedule", "workflow_dispatch"}
                or candidate.get("conclusion") not in {"success", "failure"}
                or candidate.get("headSha") != manifest.get("candidate_sha")
                or not re.fullmatch(r"[0-9a-f]{40}", manifest.get("candidate_tree", ""))
                or any(tree != manifest["candidate_tree"] for tree in trees)
                or len(trees) != 2):
            raise ValueError("Candidate source/run/tree not matched to reviewed main")
        candidate_gates = {"J1 - Quality, tests and security",
                           *(f"J2/J3 - Verified candidate ({arch})" for arch in archs)}
        candidate_successes = {job["name"] for job in candidate.get("jobs", [])
                               if job.get("conclusion") == "success"}
        if not candidate_gates <= candidate_successes:
            raise ValueError("Candidate quality, scan or integration gates missing")
    elif not REQUIRED.issubset(successes):
        raise ValueError("Run is missing successful security, integration or publication gates")
    sha = run.get("headSha", "")
    version = manifest.get("version", "")
    attempt = manifest.get("run_attempt", "")
    tag = f"v{version}-r{run_id}.{attempt}"
    reference = manifest.get("reference", "")
    if (not re.fullmatch(r"[0-9a-f]{40}", sha) or manifest.get("source") != sha
            or manifest.get("workflow_run") != run_id
            or not re.fullmatch(r"\d+\.\d+\.\d+", version)
            or not re.fullmatch(r"[1-9]\d*", attempt)
            or manifest.get("tag") != tag or not PINNED.fullmatch(reference)
            or not reference.startswith(f"{IMAGE}:{tag}@")
            or manifest.get("image") != IMAGE + "@" + reference.split("@", 1)[1]):
        raise ValueError("Release evidence does not match the approved run and immutable image")
    return reference


def read_run(run_id):
    if not re.fullmatch(r"[1-9]\d*", run_id):
        raise ValueError("Expected numeric workflow run ID")
    args = ["gh", "run", "view", run_id, "--repo", REPO, "--json",
            "databaseId,event,headBranch,headSha,conclusion,jobs"]
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True).stdout)


def commit_tree(sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected a complete source commit SHA")
    args = ["gh", "api", f"repos/{REPO}/git/commits/{sha}", "--jq", ".tree.sha"]
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def retrieve(run_id):
    run = read_run(run_id)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh", "run", "download", run_id, "--repo", REPO,
                        "--name", "ntc-release-evidence", "--dir", tmp], check=True)
        manifest = json.loads((Path(tmp) / "manifest.json").read_text())
    if manifest.get("delivery") == "same-runner-reviewed-merge":
        tree = commit_tree(run["headSha"])
        return validate_release(run_id, run, manifest, trees=[tree, tree])
    if "candidate_run" in manifest:
        candidate = read_run(manifest["candidate_run"])
        trees = [commit_tree(run["headSha"]), commit_tree(candidate["headSha"])]
        return validate_release(run_id, run, manifest, candidate, trees)
    return validate_release(run_id, run, manifest)


def apply(root, reference, activate=False):
    if not PINNED.fullmatch(reference):
        raise ValueError("Expected approved immutable NTC build reference")
    worker, example, replicas = inspect_manifests(root)
    worker = IMAGE_LINE.sub(lambda m: m[1] + reference, worker)
    example = IMAGE_LINE.sub(lambda m: m[1] + reference, example)
    if activate:
        worker = REPLICAS.sub("  replicas: 1", worker)
    # Validate all inputs before touching either manifest. Git review is the deployment boundary.
    (root / WORKER).write_text(worker)
    (root / IMPORT).write_text(example)
    inspect_manifests(root)
    print(f"Prepared {reference}; worker replicas={1 if activate else replicas}. Review git diff; no deployment.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Validate checked-in image references (offline)")
    mode.add_argument("--run-id", help="Read a successful approved NTC release from GitHub Actions")
    parser.add_argument("--activate", action="store_true",
                        help="Set replicas to one after backup, DNS verification and gap approval")
    args = parser.parse_args()
    if args.check:
        if args.activate:
            parser.error("--activate requires --run-id")
        inspect_manifests(ROOT)
        print("NTC image release gate passed")
    else:
        if not re.fullmatch(r"[1-9]\d*", args.run_id):
            parser.error("Expected numeric workflow run ID")
        apply(ROOT, retrieve(args.run_id), args.activate)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"NTC release handoff failed: {exc}") from None
