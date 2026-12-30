#!/usr/bin/env python3
"""Report-only availability checks for explicitly classified homelab services.

Raw manifests and known Helm values are inspected; this is not a renderer or a
runtime test. Unclassified workloads and intentionally single instances are not
required to scale. A finding is advisory until a separate enforcement policy is
approved.
"""
import argparse
from pathlib import Path
import yaml


def read(path):
    return [doc for doc in yaml.safe_load_all(path.read_text()) if isinstance(doc, dict)]


def hard_spread(affinity):
    terms = affinity.get("podAntiAffinity", {}).get("requiredDuringSchedulingIgnoredDuringExecution", [])
    return any(term.get("topologyKey") == "kubernetes.io/hostname" for term in terms)


def findings(root):
    inventory = read(root / "docs/architecture/service-availability-inventory.yaml")[0]
    exceptions = {(item["namespace"], item["name"]) for item in inventory["peerDiscoveryExceptions"]}
    result = []
    for item in inventory["services"]:
        name = item["name"]
        docs = read(root / item["path"])
        doc = next(d for d in docs if d.get("kind") == item["kind"] and d["metadata"]["name"] == name)
        spec = doc["spec"]
        redundant = item["class"] == "redundant"
        if item["kind"] == "HelmRelease":
            values = spec["values"]
            if item.get("chart") == "vault":
                server = values["server"]
                for label, config in (("server.service", server.get("service", {})), ("ui", values.get("ui", {}))):
                    if config.get("publishNotReadyAddresses") is not False:
                        result.append((name, f"{label} must explicitly disable unready endpoint publication"))
                replicas = server["ha"].get("replicas", 1)
                affinity = server.get("affinity", {})
                if not server.get("readinessProbe", {}).get("enabled"):
                    result.append((name, "Vault readiness probe not enabled"))
            elif item.get("chart") == "kong":
                replicas = values.get("replicaCount", 1)
                affinity = values.get("affinity", {})
                if not values.get("podDisruptionBudget", {}).get("enabled"):
                    result.append((name, "PDB not enabled"))
            else:
                result.append((name, "review rendered chart availability separately"))
                continue
        else:
            replicas = spec.get("replicas", 1)
            pod = spec["template"]["spec"]
            affinity = pod.get("affinity", {})
            if item.get("placementPatch"):
                patch = read(root / item["placementPatch"])[0]
                affinity = patch["spec"]["template"]["spec"].get("affinity", affinity)
            for container in pod.get("containers", []):
                if not container.get("ports"):
                    continue
                probe = container.get("readinessProbe", {})
                if not probe:
                    result.append((name, f"{container['name']}: no readiness probe"))
                elif "tcpSocket" in probe:
                    result.append((name, f"{container['name']}: TCP-only readiness; review protocol-level functionality"))
        if redundant:
            if replicas < item["minReplicas"]:
                result.append((name, f"declared replicas {replicas} below target {item['minReplicas']}"))
            if not hard_spread(affinity):
                result.append((name, "no verified mandatory hostname anti-affinity; review rendered placement"))
    for directory in ("infra", "platform", "services", "workloads"):
        for path in (root / directory).rglob("*.yaml"):
            if {"vendor", "candidates", "rehearsal"} & set(path.parts):
                continue
            try:
                docs = read(path)
            except (yaml.YAMLError, UnicodeError) as error:
                result.append((str(path.relative_to(root)), f"raw YAML not inspected: {type(error).__name__}"))
                continue
            for doc in docs:
                if doc.get("kind") != "Service" or doc.get("spec", {}).get("publishNotReadyAddresses") is not True:
                    continue
                identity = (doc["metadata"].get("namespace", "default"), doc["metadata"]["name"])
                if identity not in exceptions:
                    result.append((str(path.relative_to(root)), f"{identity}: publishes unready addresses; review intent"))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    args = parser.parse_args()
    warnings = findings(args.root)
    for service, message in warnings:
        print(f"ADVISORY {service}: {message}")
    print(f"Availability report: {len(warnings)} advisory findings. No enforcement.")
