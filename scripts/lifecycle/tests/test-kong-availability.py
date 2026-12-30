#!/usr/bin/env python3
"""Render and validate the Kong availability settings using the selected chart."""
from pathlib import Path
import subprocess
import tempfile
import yaml

release = yaml.safe_load(Path("services/gateway/kong/core/kong-helmrelease.yaml").read_text())
with tempfile.TemporaryDirectory() as work:
    values = Path(work) / "values.yaml"
    # Synthetic substitutions; never read live domain or address data.
    raw = yaml.safe_dump(release["spec"]["values"]).replace("${DOMAIN}", "example.invalid").replace("${KONG_EXTERNAL_LB_IP}", "192.0.2.10")
    values.write_text(raw)
    output = subprocess.check_output(
        ["helm", "template", "kong", "kong", "--repo", "https://charts.konghq.com",
         "--version", release["spec"]["chart"]["spec"]["version"], "--namespace", "kong",
         "--values", str(values)], text=True,
    )
docs = [doc for doc in yaml.safe_load_all(output) if doc]
deployment = next(doc for doc in docs if doc["kind"] == "Deployment" and doc["metadata"]["name"] == "kong-kong")
spec = deployment["spec"]
assert spec["replicas"] == 2, "Kong must have two replicas"
assert spec["strategy"]["rollingUpdate"]["maxUnavailable"] == 0
pod = spec["template"]
anti = pod["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
assert anti["topologyKey"] == "kubernetes.io/hostname"
assert all(pod["metadata"]["labels"].get(key) == value for key, value in anti["labelSelector"]["matchLabels"].items())
assert any(c.get("readinessProbe", {}).get("httpGet", {}).get("path") == "/status/ready" for c in pod["spec"]["containers"])
pdb = next(doc for doc in docs if doc["kind"] == "PodDisruptionBudget" and doc["metadata"]["name"] == "kong-kong")
assert pdb["spec"]["minAvailable"] == 1
assert all(pod["metadata"]["labels"].get(key) == value for key, value in pdb["spec"]["selector"]["matchLabels"].items())
proxy = next(doc for doc in docs if doc["kind"] == "Service" and doc["metadata"]["name"] == "kong-kong-proxy")
assert proxy["spec"]["externalTrafficPolicy"] == "Local"
assert proxy["spec"].get("publishNotReadyAddresses", False) is False
print("Kong chart availability invariants passed.")
