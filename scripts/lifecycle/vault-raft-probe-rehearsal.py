#!/usr/bin/env python3
"""Measure and render a Vault probe trial; never mutate Kubernetes or choose production values."""
import argparse
import copy
import datetime as dt
import http.client
import json
import math
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import threading
import time

import yaml

NS = "vault-raft-rehearsal"
RELEASE = "vault"
CHART = "0.34.1"
APP = "2.0.4"
LIVE_PATH = "/v1/sys/health?standbyok=true&sealedcode=204&uninitcode=204"
READY_PATH = "/v1/sys/health?standbyok=true&perfstandbyok=true"
CASES = {"fresh-pvc", "existing-pvc", "leader-restart", "follower-restart", "longhorn-reattach"}
CANDIDATE = Path(__file__).resolve().parents[2] / "infra/vault/candidates/raft-ha/helmrelease.yaml"


class RehearsalError(ValueError):
    """An intentionally secret-free diagnostic."""


def run(argv, timeout=30):
    """Do not surface raw command output: it may contain private data."""
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RehearsalError(f"{argv[0]} command failed (exit {result.returncode}); inspect locally")
    return result.stdout


def kube(context, *args):
    return ["kubectl", "--context", context, "-n", NS, "--request-timeout=8s", *args]


def pod(context, name):
    raw = run(kube(context, "get", "pod", name, "-o", "json", "--ignore-not-found"), 12)
    return json.loads(raw) if raw.strip() else None


def server_status(obj):
    return next((item for item in obj.get("status", {}).get("containerStatuses", [])
                 if item.get("name") == "vault"), {})


def elapsed(started):
    stamp = dt.datetime.fromisoformat(started.replace("Z", "+00:00"))
    return round(max(0, (dt.datetime.now(dt.timezone.utc) - stamp).total_seconds()), 2)


def port_forward(context, name):
    proc = subprocess.Popen(
        ["kubectl", "--context", context, "-n", NS, "port-forward", "--address", "127.0.0.1", f"pod/{name}", ":8200"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        until = time.monotonic() + 8
        while time.monotonic() < until and proc.poll() is None:
            readable, _, _ = select.select([proc.stdout], [], [], max(0, until - time.monotonic()))
            if readable:
                match = re.search(r"Forwarding from 127\.0\.0\.1:(\d+) -> 8200", proc.stdout.readline())
                if match:
                    # Drain connection notices so a long sealed observation cannot
                    # fill the subprocess pipe. Never print its output.
                    def drain():
                        try:
                            for _ in proc.stdout:
                                pass
                        except (OSError, ValueError):
                            pass
                    threading.Thread(target=drain, daemon=True).start()
                    return proc, int(match.group(1))
    except BaseException:
        stop_forward(proc)
        raise
    stop_forward(proc)
    raise RehearsalError("loopback port-forward did not become available")


def stop_forward(proc):
    if proc is not None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if proc.stdout:
            proc.stdout.close()


def http_status(port, path, timeout=3):
    start = time.monotonic()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path)
        status = conn.getresponse().status
        return status, round(time.monotonic() - start, 3)
    except (OSError, http.client.HTTPException):
        return None, None
    finally:
        conn.close()


def observe(args):
    # Strictly limited to the public, synthetic rehearsal names; never default
    # to the current namespace/context. The operator owns all state changes.
    name = f"vault-{args.member}"
    sts = json.loads(run(kube(args.context, "get", "statefulset", RELEASE, "-o", "json"), 12))
    spec = sts["spec"]
    containers = spec["template"]["spec"]["containers"]
    if spec["updateStrategy"]["type"] != "OnDelete" or not any(
            c["name"] == "vault" and c["image"] == f"hashicorp/vault:{APP}" for c in containers):
        raise RehearsalError("expected isolated OnDelete Vault 2.0.4 StatefulSet not found")
    old = pod(args.context, name)
    old_uid = old["metadata"]["uid"] if old else None
    if old and not args.wait_new:
        raise RehearsalError("pod already exists; use --wait-new before a supervised replacement")
    end = time.monotonic() + args.deadline_seconds
    uid = started = first = sealed_since = None
    proc = None
    max_latency = 0.0
    sealed_status = None
    sealed_passes = 0
    sealed_observed = 0.0
    post_start_failures = 0
    announced = False
    try:
        print("Waiting for the synthetic member; perform only the approved one-member operation.", file=sys.stderr)
        while time.monotonic() < end:
            obj = pod(args.context, name)
            if not obj or obj["metadata"]["uid"] == old_uid:
                time.sleep(2)
                continue
            current_uid = obj["metadata"]["uid"]
            owner = obj["metadata"].get("ownerReferences", [])
            if not any(o.get("kind") == "StatefulSet" and o.get("name") == RELEASE
                       and o.get("uid") == sts["metadata"]["uid"] and o.get("controller")
                       for o in owner):
                raise RehearsalError("unexpected pod owner; stop")
            if uid and current_uid != uid:
                raise RehearsalError("pod replaced during observation; sample invalid")
            uid = current_uid
            status = server_status(obj)
            if status.get("restartCount", 0):
                raise RehearsalError("unexpected Vault restart; sample invalid")
            running = status.get("state", {}).get("running", {})
            if not running:
                time.sleep(2)
                continue
            if started and started != running["startedAt"]:
                raise RehearsalError("container restarted during observation")
            started = running["startedAt"]
            if proc is None or proc.poll() is not None:
                stop_forward(proc)
                proc = None
                try:
                    proc, port = port_forward(args.context, name)
                except RehearsalError:
                    if first is not None:
                        post_start_failures += 1
                    time.sleep(2)
                    continue
            live, latency = http_status(port, LIVE_PATH)
            ready, _ = http_status(port, READY_PATH)
            if live is not None and 200 <= live < 300:
                if latency is not None:
                    max_latency = max(max_latency, latency)
                if first is None:
                    if ready is None:
                        time.sleep(2)
                        continue
                    if live != 204 or ready not in (501, 503):
                        raise RehearsalError("expected sealed/uninitialized health before manual unseal")
                    first = elapsed(started)
                    sealed_since = time.monotonic()
                    sealed_status = ready
                if live == 204 and ready in (501, 503):
                    sealed_passes += 1
                    sealed_observed = round(time.monotonic() - sealed_since, 2)
                    if time.monotonic() - sealed_since >= args.sealed_seconds and not announced:
                        announced = True
                        print("Requested sealed observation complete. Operator may now join/unseal.", file=sys.stderr)
            elif first is not None:
                post_start_failures += 1
            if ready is not None and 200 <= ready < 300:
                if not announced:
                    raise RehearsalError("member unsealed before sealed observation gate")
                if status.get("ready") and live == 200:
                    observed_container = next(c for c in obj["spec"]["containers"] if c["name"] == "vault")
                    started_dt = dt.datetime.fromisoformat(started.replace("Z", "+00:00"))
                    created_dt = dt.datetime.fromisoformat(obj["metadata"]["creationTimestamp"].replace("Z", "+00:00"))
                    return {
                        "case": args.case,
                        "pod_to_container_seconds": round(max(0, (started_dt - created_dt).total_seconds()), 2),
                        "configured_liveness_delay_seconds": observed_container.get("livenessProbe", {}).get("initialDelaySeconds"),
                        "sealed_observed_seconds": sealed_observed,
                        "container_to_health_seconds": first,
                        "container_to_ready_seconds": elapsed(started),
                        "max_liveness_response_seconds": max_latency,
                        "sealed_liveness_http": 204,
                        "sealed_readiness_http": sealed_status,
                        "sealed_samples": sealed_passes,
                        "unexpected_restarts": 0,
                        "post_start_failures": post_start_failures,
                    }
            time.sleep(2)
        raise RehearsalError("observation deadline expired; no valid sample produced")
    finally:
        stop_forward(proc)


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def derive_delay(samples, margin, cap, baseline, timeout, trial):
    if not samples or type(margin) is not int or type(cap) is not int or margin <= 0 or cap < baseline:
        raise RehearsalError("positive margin, bounded cap and evidence samples are required")
    seen = set()
    for sample in samples:
        if not isinstance(sample, dict):
            raise RehearsalError("sample must be a JSON object")
        case = sample.get("case")
        duration = sample.get("container_to_health_seconds")
        response = sample.get("max_liveness_response_seconds")
        if (case not in CASES or not numeric(duration) or not numeric(response)
                or not numeric(sample.get("container_to_ready_seconds"))
                or sample["container_to_ready_seconds"] < duration
                or response >= timeout
                or sample.get("sealed_liveness_http") != 204
                or sample.get("sealed_readiness_http") not in (501, 503)
                or type(sample.get("sealed_samples")) is not int or sample["sealed_samples"] < 1
                or sample.get("unexpected_restarts") != 0
                or sample.get("post_start_failures") != 0):
            raise RehearsalError("invalid or failing sample; investigate before choosing a grace period")
        seen.add(case)
    if not trial and seen != CASES:
        raise RehearsalError("full timing matrix incomplete; use --trial only for isolated rehearsal")
    delay = max(baseline, math.ceil(max(s["container_to_health_seconds"] for s in samples))) + margin
    if delay > cap:
        raise RehearsalError("measured startup plus margin exceeds operator-approved cap")
    return delay


def verify_render(documents, delay, *, expected_replicas=3):
    prohibited = {"ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition",
                  "MutatingWebhookConfiguration", "ValidatingWebhookConfiguration", "Namespace"}
    if any(d.get("kind") in prohibited for d in documents):
        raise RehearsalError("render creates cluster-scoped resources; stop")
    sts = [d for d in documents if d.get("kind") == "StatefulSet" and d["metadata"]["name"] == RELEASE]
    if len(sts) != 1:
        raise RehearsalError("expected exactly one Vault StatefulSet")
    spec = sts[0]["spec"]
    if spec["replicas"] != expected_replicas or spec["updateStrategy"]["type"] != "OnDelete":
        raise RehearsalError("replicas or update strategy changed")
    pvc = spec["volumeClaimTemplates"]
    if (len(pvc) != 1 or pvc[0]["metadata"]["name"] != "data"
            or pvc[0]["spec"]["storageClassName"] != "longhorn-worker"
            or pvc[0]["spec"]["accessModes"] != ["ReadWriteOnce"]
            or pvc[0]["spec"]["resources"]["requests"]["storage"] != "10Gi"):
        raise RehearsalError("unexpected Raft PVC template")
    containers = spec["template"]["spec"]["containers"]
    vault = next(c for c in containers if c["name"] == "vault")
    if vault["image"] != f"hashicorp/vault:{APP}":
        raise RehearsalError("unexpected Vault image")
    if vault["readinessProbe"]["httpGet"] != {"path": READY_PATH, "port": 8200, "scheme": "HTTP"}:
        raise RehearsalError("unexpected readiness HTTP action")
    if "startupProbe" in vault:
        raise RehearsalError("unexpected server startup probe")
    if delay is None:
        # Current release can retain its original diagnostic liveness disable.
        return vault
    live = vault["livenessProbe"]
    if (live["httpGet"] != {"path": LIVE_PATH, "port": 8200, "scheme": "HTTP"}
            or live["initialDelaySeconds"] != delay
            or live["timeoutSeconds"] != 3 or live["periodSeconds"] != 5
            or live["failureThreshold"] != 2 or live["successThreshold"] != 1):
        raise RehearsalError("unexpected liveness configuration")
    return vault


def prepare(args):
    candidate = yaml.safe_load(CANDIDATE.read_text())
    spec = candidate["spec"]
    if spec["chart"]["spec"]["version"] != CHART:
        raise RehearsalError("candidate chart changed; review helper before using it")
    chart = yaml.safe_load(run(["helm", "show", "chart", str(args.chart)]))
    if (chart["name"], str(chart["version"]), str(chart["appVersion"])) != (RELEASE, CHART, APP):
        raise RehearsalError("expected reviewed local Vault 0.34.1 archive")
    candidate_values = copy.deepcopy(spec["values"])
    candidate_values["server"]["authDelegator"] = {"enabled": False}
    candidate_values["server"]["ha"]["replicas"] = 3
    # CI renders repository candidate values. The actual operator trial can
    # preserve the current synthetic release's computed values instead.
    baseline = candidate_values["server"]["livenessProbe"]["initialDelaySeconds"]
    values = yaml.safe_load(args.current_values.read_text()) if args.current_values else candidate_values
    if (values["server"]["authDelegator"]["enabled"] is not False
            or values["server"]["ha"]["replicas"] != 3):
        raise RehearsalError("current rehearsal values do not preserve isolation/replicas")
    samples = [json.loads(p.read_text()) for p in args.sample]
    delay = derive_delay(samples, args.margin_seconds, args.max_grace_seconds,
                         baseline, 3, args.trial)
    os.umask(0o077)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)

    def render(name, data, expected):
        path = args.output / f"{name}-values.yaml"
        path.write_text(yaml.safe_dump(data, sort_keys=False))
        rendered = run(["helm", "template", RELEASE, str(args.chart), "-n", NS, "-f", str(path)], 90)
        docs = [d for d in yaml.safe_load_all(rendered) if d]
        verify_render(docs, expected)
        (args.output / f"{name}-rendered.yaml").write_text(rendered)
        return docs

    before = render("baseline", values, None if args.current_values else baseline)
    values["server"]["livenessProbe"] = copy.deepcopy(candidate_values["server"]["livenessProbe"])
    values["server"]["livenessProbe"]["initialDelaySeconds"] = delay
    values["server"]["livenessProbe"]["execCommand"] = []
    after = render("probe-trial", values, delay)
    # Only the Vault container's liveness block is allowed to change.
    verify_render(before, None).pop("livenessProbe", None)
    verify_render(after, delay).pop("livenessProbe")
    if before != after:
        raise RehearsalError("unexpected difference between baseline and trial renders; do not apply")
    (args.output / "RENDER-VALIDATED").write_text("Rehearsal render validated; not production approval.\n")
    print(f"Rendered isolated trial: initialDelaySeconds={delay}; no cluster changes made.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    obs = sub.add_parser("observe", help="read-only measurement of one synthetic member")
    obs.add_argument("--context", required=True)
    obs.add_argument("--member", type=int, choices=range(3), required=True)
    obs.add_argument("--case", choices=sorted(CASES), required=True)
    obs.add_argument("--wait-new", action="store_true")
    obs.add_argument("--sealed-seconds", type=int, required=True)
    obs.add_argument("--deadline-seconds", type=int, required=True)
    plan = sub.add_parser("prepare", help="render an isolated, evidence-derived trial")
    plan.add_argument("--sample", type=Path, action="append", required=True)
    plan.add_argument("--chart", type=Path, required=True)
    plan.add_argument("--current-values", type=Path, help="private current synthetic release computed values")
    plan.add_argument("--margin-seconds", type=int, required=True)
    plan.add_argument("--max-grace-seconds", type=int, required=True)
    plan.add_argument("--output", type=Path, required=True)
    plan.add_argument("--trial", action="store_true", help="permit incomplete timing matrix for trial only")
    args = parser.parse_args()
    try:
        if args.command == "observe":
            if not 0 <= args.sealed_seconds < args.deadline_seconds <= 3600:
                raise RehearsalError("invalid sealed observation/deadline window")
            print(json.dumps(observe(args), indent=2))
        else:
            if not args.chart.is_file():
                raise RehearsalError("download and review the pinned chart archive first")
            prepare(args)
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration, OSError, subprocess.TimeoutExpired, yaml.YAMLError) as exc:
        # Never echo arbitrary payloads, raw errors or private operational data.
        if isinstance(exc, RehearsalError):
            print(f"STOP: {exc}", file=sys.stderr)
        else:
            print("STOP: command, input or render was invalid; inspect locally", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
