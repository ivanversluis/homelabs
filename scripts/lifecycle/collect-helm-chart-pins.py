#!/usr/bin/env python3
"""Collect only installed chart versions for the reviewed range pins; read JSON on stdin."""
import json
import re
import sys
from pathlib import Path

TARGETS = {
    ("monitoring", "kube-prometheus-stack"): ("platform/observability/monitoring/kps/helmrelease.yaml", "91."),
    ("kube-system", "metrics-server"): ("platform/observability/monitoring/metrics-server/helmrelease.yaml", "3."),
    ("cert-manager", "cert-manager"): ("platform/security/cert-manager/cert-manager-helmrelease.yaml", "1.21."),
    ("metallb-system", "metallb"): ("platform/networking/metallb/k8s/metallb-helmrelease.yaml", "0.16."),
    ("kong", "kong"): ("services/gateway/kong/core/kong-helmrelease.yaml", "3.4."),
}
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


def collect(data):
    items = {(x["metadata"]["namespace"], x["metadata"]["name"]): x for x in data["items"]}
    result = {}
    errors = []
    for key, (path, prefix) in TARGETS.items():
        hr = items.get(key, {})
        status = hr.get("status", {})
        history = status.get("history", [])
        latest = history[0] if history else {}
        version = latest.get("chartVersion", "")
        ready = any(c.get("type") == "Ready" and c.get("status") == "True"
                    for c in status.get("conditions", []))
        if (not ready or status.get("observedGeneration") != hr.get("metadata", {}).get("generation")
                or latest.get("status") != "deployed" or status.get("lastAttemptedRevision") != version
                or not VERSION.fullmatch(version) or not version.startswith(prefix)):
            errors.append("/".join(key) + ": no verified current deployed chart version")
        else:
            result[path] = version
    if errors:
        raise ValueError("; ".join(errors))
    return result


def validate_checkout(root):
    for path, prefix in TARGETS.values():
        versions = re.findall(r'^\s+version:\s*["\']?([^"\'\s#]+)', (root / path).read_text(), re.M)
        if len(versions) != 1 or not VERSION.fullmatch(versions[0]) or not versions[0].startswith(prefix):
            raise ValueError(f"{path}: exact reviewed chart pin required")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--validate-checkout"]:
            validate_checkout(Path(__file__).resolve().parents[2])
        elif not sys.argv[1:]:
            print(json.dumps(collect(json.load(sys.stdin)), indent=2, sort_keys=True))
        else:
            raise ValueError("use --validate-checkout or pass HelmRelease JSON on stdin")
    except (ValueError, KeyError, TypeError) as error:
        print(f"Chart pin evidence unavailable: {error}", file=sys.stderr)
        sys.exit(1)
