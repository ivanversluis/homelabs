#!/usr/bin/env python3
"""Verify the production Vault chart's client/peer Service readiness boundaries."""
import argparse
import copy
from pathlib import Path
import subprocess
import tempfile

import yaml


CLIENT_SERVICES = {"vault", "vault-active", "vault-standby", "vault-ui"}


def render(chart, values):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "values.yaml"
        path.write_text(yaml.safe_dump(values))
        output = subprocess.check_output(
            ["helm", "template", "vault", chart, "--namespace", "vault", "-f", str(path)],
            text=True,
        )
    resources = {}
    for doc in yaml.safe_load_all(output):
        if not doc:
            continue
        key = (doc["apiVersion"], doc["kind"], doc["metadata"].get("namespace", ""), doc["metadata"]["name"])
        if key in resources:
            raise ValueError(f"duplicate rendered resource: {key}")
        resources[key] = doc
    return resources


def verify(values, chart):
    if values["server"]["service"]["publishNotReadyAddresses"] is not False:
        raise ValueError("server client Services must exclude unready endpoints")
    if values["ui"]["publishNotReadyAddresses"] is not False:
        raise ValueError("UI Service must exclude unready endpoints")

    # Compare against a counterfactual render with only the two flags reversed.
    # This proves that the flags do not change selectors, workloads or storage.
    before_values = copy.deepcopy(values)
    before_values["server"]["service"]["publishNotReadyAddresses"] = True
    before_values["ui"]["publishNotReadyAddresses"] = True
    before = render(chart, before_values)
    after = render(chart, values)
    observed = set()
    for key, resource in after.items():
        name = resource["metadata"]["name"]
        if resource["kind"] != "Service":
            continue
        if name in CLIENT_SERVICES:
            if resource["spec"]["publishNotReadyAddresses"] is not False:
                raise ValueError(f"{name} publishes unready endpoints")
            if before[key]["spec"]["publishNotReadyAddresses"] is not True:
                raise ValueError(f"{name} did not respond to the readiness setting")
            observed.add(name)
            before[key]["spec"]["publishNotReadyAddresses"] = False
        elif name == "vault-internal":
            if resource["spec"]["publishNotReadyAddresses"] is not True:
                raise ValueError("Raft headless Service must publish unready endpoints")
            if resource["spec"]["clusterIP"] != "None":
                raise ValueError("Raft discovery Service must remain headless")
            observed.add(name)
    if observed != CLIENT_SERVICES | {"vault-internal"}:
        raise ValueError(f"missing Vault Services: {observed}")
    if before != after:
        raise ValueError("readiness flags changed more than client Service publication")
    print("Vault client Services respect readiness; Raft discovery and other resources unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chart", required=True)
    parser.add_argument("--release", default="infra/vault/helmrelease.yaml")
    args = parser.parse_args()
    release = yaml.safe_load(Path(args.release).read_text())
    verify(release["spec"]["values"], args.chart)
