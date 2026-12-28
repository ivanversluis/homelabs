#!/usr/bin/env python3
"""Fail-closed, backup-aware retention for the Prometheus Longhorn PVC only."""
import datetime as dt
import json
import os
import subprocess
import sys

NS = "longhorn-system"
GIB = 1024 ** 3
MAX_AGE = 36 * 3600
KEEP = 2


def timestamp(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def kubectl(*args):
    return subprocess.check_output(
        ["kubectl", "--kubeconfig=/etc/kubernetes/admin.conf", *args],
        text=True, timeout=30
    )


def get(kind, *args):
    return json.loads(kubectl("-n", NS, "get", kind, *args, "-o", "json"))


def plan(volume, target, backups, replicas, nodes, snapshots, engines, now):
    """Select at most one explicitly backup-associated, obsolete local snapshot."""
    name = volume["metadata"]["name"]
    spec, status = volume["spec"], volume["status"]
    if spec.get("backupTargetName", "default") != "default" or target["status"].get("available") is not True:
        raise ValueError("backup target is not confirmed available")
    if status.get("robustness") != "healthy" or status.get("state") != "attached":
        raise ValueError("volume is not healthy and attached")
    completed = set()
    fresh = False
    for b in backups:
        s = b.get("status", {})
        if s.get("volumeName") != name:
            continue
        if s.get("state") not in ("Completed", "Error"):
            raise ValueError("backup still active or state unknown")
        if s.get("state") == "Completed" and s.get("progress") == 100:
            completed.add(s["snapshotName"])
            age = now - timestamp(s["backupCreatedAt"])
            fresh |= 0 <= age <= MAX_AGE
    if not fresh:
        raise ValueError("no completed backup within 36 hours")
    relevant = [r for r in replicas if r["spec"].get("volumeName") == name]
    if len(relevant) != int(spec["numberOfReplicas"]) or len(relevant) < 2:
        raise ValueError("replica inventory does not match desired redundancy")
    if len({r["spec"].get("nodeID") for r in relevant}) != len(relevant):
        raise ValueError("replicas are not on separate nodes")
    node_map = {n["metadata"]["name"]: n for n in nodes}
    for r in relevant:
        if r["status"].get("currentState") != "running":
            raise ValueError("replica is not running")
        disk_id = r["spec"]["diskID"]
        disks = node_map[r["spec"]["nodeID"]]["status"]["diskStatus"]
        disk = next((d for d in disks.values() if d.get("diskUUID") == disk_id), None)
        if disk is None or int(disk["storageAvailable"]) < int(spec["size"]) + 15 * GIB:
            raise ValueError("insufficient replica disk headroom")
        conditions = {c["type"]: c["status"] for c in disk.get("conditions", [])}
        if conditions.get("Ready") != "True" or conditions.get("Schedulable") != "True":
            raise ValueError("replica disk is not ready and schedulable")
    active = [e for e in engines if e["spec"].get("volumeName") == name]
    if len(active) != 1 or active[0]["status"].get("currentState") != "running":
        raise ValueError("cannot confirm a single running engine")
    engine = active[0]["status"]
    if any(p.get("isPurging") or p.get("error") for p in (engine.get("purgeStatus") or {}).values()):
        raise ValueError("snapshot purge active or failed")
    modes = engine.get("replicaModeMap") or {}
    if len(modes) != len(relevant) or any(m != "RW" for m in modes.values()):
        raise ValueError("engine has non-RW or missing replicas")
    chain = [s for s in snapshots if s["spec"].get("volume") == name]
    if any(s["metadata"].get("deletionTimestamp") or s["status"].get("markRemoved")
           or s["status"].get("readyToUse") is not True for s in chain):
        raise ValueError("snapshot chain undergoing cleanup or not ready")
    chain.sort(key=lambda s: timestamp(s["status"]["creationTime"]), reverse=True)
    for s in reversed(chain[KEEP:]):
        candidate = s["metadata"]["name"]
        # Never auto-remove manual, CSI or system-upgrade recovery snapshots.
        if candidate.startswith(("backup-d-", "backup-w-", "backup-m-")) and candidate in completed:
            return candidate
    return None


def main():
    pv = json.loads(kubectl("-n", "observability", "get", "pvc", "prometheus-data", "-o", "json"))
    name = pv["spec"]["volumeName"]
    if not name or pv["status"]["phase"] != "Bound":
        raise ValueError("Prometheus PVC must be bound")
    volume = get("volumes.longhorn.io", name)
    candidate = plan(volume, get("backuptargets.longhorn.io", "default"),
                     get("backups.longhorn.io")["items"],
                     get("replicas.longhorn.io")["items"], get("nodes.longhorn.io")["items"],
                     get("snapshots.longhorn.io")["items"], get("engines.longhorn.io")["items"],
                     dt.datetime.now(dt.timezone.utc).timestamp())
    if not candidate:
        print("No eligible obsolete backup snapshot")
    elif os.getenv("STORAGE_LIFECYCLE_APPLY") == "true":
        # Recheck association and UID immediately before deleting; never delete a
        # backup CR or raw image. One deletion per run; no finalizer manipulation.
        snapshot = get("snapshots.longhorn.io", candidate)
        if snapshot["spec"]["volume"] != name or snapshot["metadata"].get("deletionTimestamp"):
            raise ValueError("candidate changed since preflight")
        print(kubectl("-n", NS, "delete", "snapshots.longhorn.io", candidate, "--wait=false"))
    else:
        print("DRY RUN: eligible snapshot", candidate)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print("Storage lifecycle blocked:", error, file=sys.stderr)
        sys.exit(1)
