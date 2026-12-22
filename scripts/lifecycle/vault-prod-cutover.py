#!/usr/bin/env python3
"""Render local, operator-reviewed Vault cutover manifests. No cluster writes."""
import argparse
import copy
import json
from pathlib import Path

import yaml


NS = "vault"
IMAGE = "hashicorp/vault:2.0.4"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--grace", type=int, required=True,
                        help="Locally approved, evidence-derived liveness delay")
    args = parser.parse_args()
    work = args.work
    require(60 <= args.grace <= 180, "Grace must be within the reviewed 60-180s bound")
    repo = Path(__file__).resolve().parents[2]
    candidate = repo / "infra/vault/candidates/raft-ha"
    base = list(yaml.safe_load_all((candidate / "rehearsal/base.yaml").read_text()))
    job = yaml.safe_load((candidate / "rehearsal/migrate-job.yaml").read_text())
    hr = yaml.safe_load((candidate / "helmrelease.yaml").read_text())
    before = json.loads((work / "helmrelease-before.json").read_text())
    pod = json.loads((work / "pod-before.json").read_text())
    pvc = json.loads((work / "pvc-before.json").read_text())
    pv = json.loads((work / "pv-before.json").read_text())
    tracked = yaml.safe_load((repo / "infra/vault/helmrelease.yaml").read_text())
    require(before["metadata"]["namespace"] == NS and before["metadata"]["name"] == "vault",
            "Wrong HelmRelease")
    require(before["spec"]["values"] == tracked["spec"]["values"],
            "Live Helm values differ from tracked standalone config; review drift")
    require(before["spec"]["chart"]["spec"]["version"] == "0.34.1" and
            hr["spec"]["chart"]["spec"]["version"] == "0.34.1" and
            before["spec"]["values"]["server"]["standalone"]["enabled"] is True,
            "Unexpected chart or source mode")
    require(pod["metadata"]["namespace"] == NS and pod["metadata"]["name"] == "vault-0" and
            any(c["name"] == "vault" and c["image"] == IMAGE for c in pod["spec"]["containers"]) and
            any(v.get("persistentVolumeClaim", {}).get("claimName") == "data-vault-0"
                for v in pod["spec"]["volumes"]), "Unexpected source Pod or claim")
    require(pvc["metadata"]["namespace"] == NS and pvc["metadata"]["name"] == "data-vault-0" and
            pvc["status"]["phase"] == "Bound" and pvc["spec"]["storageClassName"] == "local-path" and
            pvc["spec"]["volumeName"] == pv["metadata"]["name"] and
            pv["spec"]["persistentVolumeReclaimPolicy"] == "Retain" and
            pv["spec"]["claimRef"]["uid"] == pvc["metadata"]["uid"] and
            pv["spec"]["claimRef"]["namespace"] == NS and
            pvc["spec"]["resources"]["requests"]["storage"] == "10Gi", "Unexpected source PV/PVC")

    def named(kind, name):
        return copy.deepcopy(next(d for d in base if d and d["kind"] == kind and d["metadata"]["name"] == name))

    def claim(name):
        result = named("PersistentVolumeClaim", "data-vault-0")
        result["metadata"] = {"name": name, "namespace": NS}
        return result

    def loader(name, claim_name, read_only=False):
        result = named("Pod", "vault-file-source")
        result["metadata"] = {"name": name, "namespace": NS, "labels": {"app": name}}
        spec = result["spec"]
        spec["automountServiceAccountToken"] = False
        container = spec["containers"][0]
        container["name"] = "loader"
        container["command"] = ["/bin/sh", "-ec"]
        container["args"] = ["sleep 86400"]
        container.pop("env", None)
        container["volumeMounts"] = [{"name": "data", "mountPath": "/vault/data", "readOnly": read_only}]
        spec["volumes"] = [{"name": "data", "persistentVolumeClaim": {"claimName": claim_name, "readOnly": read_only}}]
        if read_only:
            # The original local-path PV may be on the control plane; do not
            # inherit the synthetic worker-only affinity. PV node affinity
            # and the original pod's tolerations constrain placement.
            spec.pop("affinity", None)
            for key in ("tolerations", "nodeSelector"):
                if key in pod["spec"]:
                    spec[key] = copy.deepcopy(pod["spec"][key])
        return result

    config = named("ConfigMap", "vault-rehearsal-config")
    config["metadata"] = {"name": "vault-prod-migrate-config", "namespace": NS}
    config["data"] = {"migrate.hcl": config["data"]["migrate.hcl"].replace('path = "/source"', 'path = "/source/restored"')}
    job["metadata"] = {"name": "vault-prod-file-to-raft", "namespace": NS}
    job["spec"]["template"]["metadata"]["labels"] = {"app": "vault-prod-file-to-raft"}
    job_spec = job["spec"]["template"]["spec"]
    job_spec["automountServiceAccountToken"] = False
    for volume in job_spec["volumes"]:
        if volume["name"] == "config":
            volume["configMap"]["name"] = config["metadata"]["name"]
        elif volume["name"] == "source":
            volume["persistentVolumeClaim"]["claimName"] = "vault-migration-source"

    manifests = {
        "cold-reader.yaml": [loader("vault-prod-cold-reader", "data-vault-0", True)],
        "scratch-loader.yaml": [claim("vault-migration-source"), loader("vault-prod-scratch-loader", "vault-migration-source")],
        "destination.yaml": [claim("data-vault-0")],
        "migration.yaml": [config, job],
    }
    for filename, docs in manifests.items():
        (work / filename).write_text(yaml.safe_dump_all(docs, sort_keys=False))

    # Keep production RBAC enabled. Never import entire rehearsal values.
    spec = hr["spec"]
    spec["values"]["server"]["authDelegator"] = {"enabled": True}
    spec["values"]["server"]["livenessProbe"]["initialDelaySeconds"] = args.grace
    for action in ("install", "upgrade"):
        spec[action]["remediation"] = {"retries": 0, "remediateLastFailure": False}
    # Store the final desired state without the temporary maintenance wait override.
    final = copy.deepcopy(hr)
    (work / "helmrelease-final.yaml").write_text(yaml.safe_dump(final, sort_keys=False))
    for n in (1, 2, 3):
        s = copy.deepcopy(spec)
        s["values"]["server"]["ha"]["replicas"] = n
        for action in ("install", "upgrade"):
            s[action]["disableWait"] = True
        # Replace the entire values object, rather than a merge patch that
        # might retain the old standalone config. Parent Flux remains suspended.
        patch = [{"op": "add", "path": "/spec/" + k, "value": s[k]}
                 for k in ("values", "install", "upgrade")]
        (work / f"stage-{n}.json").write_text(json.dumps(patch, indent=2) + "\n")
        (work / f"values-{n}.yaml").write_text(yaml.safe_dump(s["values"], sort_keys=False))
    print("Rendered local operator files; no Kubernetes writes. Review every manifest before applying.")


if __name__ == "__main__":
    main()
