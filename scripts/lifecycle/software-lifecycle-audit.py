#!/usr/bin/env python3
"""Read-only lifecycle audit. Public CI uses Git only; live evidence stays local."""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = ("platform", "infra", "services", "workloads", "compute")
IMAGE = re.compile(r'^\s*(?:-\s*)?image:\s*["\']?([^\s"\'#]+)', re.M)
VERSION = re.compile(r'^(?:v|release-|n8n@)?(\d+)\.(\d+)(?:\.(\d+))?(?:-alpine[\d.]*)?$')


def version(value):
    match = VERSION.fullmatch(value)
    return tuple(int(x or 0) for x in match.groups()) if match else None


def normalize(image):
    if image.startswith("docker.io/"):
        image = image[len("docker.io/"):]
    if image.startswith("library/"):
        image = image[len("library/"):]
    return image


def tag(image):
    if "@" in image:
        return None
    last = image.rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


def desired(root, entry):
    path = root / entry["path"]
    if not path.exists():
        return None
    # Match the named container only, not init containers or adjacent sidecars.
    text = path.read_text(encoding="utf-8")
    pattern = r'^([ \t]*)- name:\s*' + re.escape(entry["container"]) + r'\s*\n'
    for m in re.finditer(pattern, text, re.M):
        for line in text[m.end():].splitlines():
            if line.strip() and len(line) - len(line.lstrip()) <= len(m.group(1)):
                break
            match = IMAGE.match(line)
            if match:
                return match.group(1)
    return None


def request(url, github=False):
    headers = {"User-Agent": "homelabs-lifecycle-audit", "Accept": "application/json" if github else "text/html"}
    if github and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12) as response:
        return response.read(2_000_000).decode("utf-8")


def postgres_current(html, major):
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, re.I | re.S):
        cells = [re.sub(r"<[^>]+>", "", x).strip()
                 for x in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)]
        if len(cells) >= 3 and cells[0] == str(major) and re.fullmatch(r"\d+\.\d+", cells[1]):
            return cells[1], cells[2].lower() == "yes"
    raise ValueError("PostgreSQL major not found in policy table")


def release(entry, current, cache):
    source = entry["source"]
    if not source:
        return None, None
    if source == "postgres":
        v = version(current or "")
        if not v:
            return None, None
        if source not in cache:
            cache[source] = request("https://www.postgresql.org/support/versioning/")
        return postgres_current(cache[source], v[0])
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source):
        raise ValueError("invalid upstream source")
    if source not in cache:
        cache[source] = json.loads(request("https://api.github.com/repos/" + source + "/releases/latest", github=True))["tag_name"]
    return cache[source], None


def runtime(entry, image, live):
    if live is None:
        return "not-checked"
    items = live.get("items", [])
    matches = [x for x in items if x.get("kind") == entry["kind"] and
               x.get("metadata", {}).get("namespace") == entry["namespace"] and
               x.get("metadata", {}).get("name") == entry["name"]]
    if len(matches) != 1:
        return "missing"
    workload = matches[0]
    spec = workload.get("spec", {})
    containers = spec.get("template", {}).get("spec", {}).get("containers", [])
    actual = next((x.get("image") for x in containers if x.get("name") == entry["container"]), None)
    if not actual or normalize(actual) != normalize(image):
        return "desired-drift"
    status = workload.get("status", {})
    if status.get("observedGeneration") != workload["metadata"].get("generation"):
        return "rollout-unverified"
    wanted = status.get("desiredNumberScheduled") if entry["kind"] == "DaemonSet" else spec.get("replicas", 1)
    ready = status.get("numberReady") if entry["kind"] == "DaemonSet" else status.get("readyReplicas")
    if not wanted:
        return "not-running"
    if ready != wanted:
        return "rollout-unverified"
    owners = {workload["metadata"].get("uid")}
    if entry["kind"] == "Deployment":
        owners |= {x["metadata"]["uid"] for x in items if x.get("kind") == "ReplicaSet" and
                   any(o.get("uid") in owners for o in x.get("metadata", {}).get("ownerReferences", []))}
    pods = [x for x in items if x.get("kind") == "Pod" and not x.get("metadata", {}).get("deletionTimestamp") and
            any(o.get("uid") in owners for o in x.get("metadata", {}).get("ownerReferences", []))]
    if len(pods) != wanted:
        return "rollout-unverified"
    for pod in pods:
        state = next((x for x in pod.get("status", {}).get("containerStatuses", [])
                      if x.get("name") == entry["container"]), {})
        if not state.get("ready") or not state.get("imageID") or normalize(state.get("image", "")) != normalize(image):
            return "runtime-drift-or-unready"
    return "matched"


def coverage(root, catalog):
    tracked = {e["path"] for e in catalog}
    total = known = 0
    for directory in ROOTS:
        for path in sorted((root / directory).rglob("*")):
            if path.suffix not in (".yaml", ".yml") or "vendor" in path.parts:
                continue
            n = len(IMAGE.findall(path.read_text(encoding="utf-8")))
            total += n
            if path.relative_to(root).as_posix() in tracked:
                known += n
    return {"direct_image_references": total, "references_in_catalogued_files": known,
            "references_outside_catalogued_files": total - known}


def audit(root, catalog, today, offline=False, live=None):
    results = []
    cache = {}
    for entry in catalog:
        image = desired(root, entry)
        if image is None:
            if entry.get("optional") and not (root / entry["path"]).exists():
                continue
            results.append({"id": entry["id"], "release_status": "desired-unknown",
                            "support_status": "unknown", "runtime_status": "not-checked"})
            continue
        current = tag(image)
        support = "unknown"
        if entry.get("eol") and (entry.get("source") != "postgres" or (version(current or "") or (0,))[0] == 16):
            remaining = (dt.date.fromisoformat(entry["eol"]) - today).days
            support = "eol" if remaining <= 0 else "eol-soon" if remaining <= 90 else "supported-until-date"
        latest = None
        release_status = "not-checked" if offline else "unknown"
        if not offline:
            try:
                latest, supported = release(entry, current, cache)
                if supported is False:
                    support = "eol"
                elif supported is True and support == "unknown":
                    support = "supported"
                old, new = version(current or ""), version(latest or "")
                if old and new:
                    release_status = "update-available" if new > old else "current" if new == old else "ahead-of-source"
            except (OSError, ValueError, KeyError, TypeError):
                release_status = "lookup-failed"
        results.append({"id": entry["id"], "desired_image": image, "upstream_release": latest,
                        "release_status": release_status, "support_status": support,
                        "runtime_status": runtime(entry, image, live), "reference": entry["reference"],
                        "eol": entry.get("eol")})
    return {"date": today.isoformat(), "scope": "curated applications; direct image reference file coverage only",
            "coverage": coverage(root, catalog), "results": results}


def summary(report):
    counts = {field: dict(Counter(x[field] for x in report["results"]))
              for field in ("support_status", "release_status", "runtime_status")}
    return counts


def metrics(report):
    yield "# TYPE homelab_software_lifecycle_status gauge"
    for row in report["results"]:
        for category in ("support_status", "release_status", "runtime_status"):
            yield 'homelab_software_lifecycle_status{application="%s",category="%s",status="%s"} 1' % (row["id"], category, row[category])
    yield "# TYPE homelab_software_lifecycle_audit_timestamp_seconds gauge"
    yield f"homelab_software_lifecycle_audit_timestamp_seconds {int(dt.datetime.now(dt.timezone.utc).timestamp())}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--live-json", type=Path, help="Local-only kubectl JSON; never upload it")
    parser.add_argument("--format", choices=("json", "summary", "prometheus"), default="json")
    args = parser.parse_args()
    catalog = json.loads((ROOT / "docs/lifecycle/software-lifecycle.json").read_text())
    live = json.loads(args.live_json.read_text()) if args.live_json else None
    report = audit(ROOT, catalog, dt.datetime.now(dt.timezone.utc).date(), args.offline, live)
    if args.format == "prometheus":
        print("\n".join(metrics(report)))
    else:
        print(json.dumps(summary(report) if args.format == "summary" else report, indent=2, sort_keys=True))
    # Failed lookups are operational failures, not proof of currency.
    return int(any(r["release_status"] in ("lookup-failed", "desired-unknown") for r in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
