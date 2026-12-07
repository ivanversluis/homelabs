#!/usr/bin/env python3
"""Static regression test for the weather exporter, Vault, zero-trust and Prometheus integration.

No Kubernetes or Vault credentials are needed. Requires PyYAML and kubectl kustomize.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPORTERS = ROOT / "services/telemetry/home-exporters"
OBS = ROOT / "platform/observability"


def load_yaml(path):
    return yaml.safe_load(path.read_text())


def objects(path):
    return list(yaml.safe_load_all(subprocess.check_output(
        ["kubectl", "kustomize", str(path)], text=True)))


def get(items, kind, name):
    hits = [o for o in items if o["kind"] == kind and o["metadata"]["name"] == name]
    assert len(hits) == 1, (kind, name, len(hits))
    return hits[0]


exporters = objects(EXPORTERS)
deployment = get(exporters, "Deployment", "weather-prometheus-exporter")
service = get(exporters, "Service", "weather-prometheus-exporter")
configmap = get(exporters, "ConfigMap", "weather-prometheus-exporter-config")
netpol = get(exporters, "NetworkPolicy", "weather-prometheus-exporter")
general = get(exporters, "NetworkPolicy", "allow-same-namespace")
location = get(exporters, "ExternalSecret", "weather-prometheus-exporter-location")
registry = get(exporters, "ExternalSecret", "weather-prometheus-exporter-ghcr")

assert all(o["metadata"]["namespace"] == "home-exporters" for o in
           [deployment, service, configmap, netpol, general, location, registry])
assert configmap["data"]["WEATHER_LATITUDE"] == "52.3676"
assert configmap["data"]["WEATHER_LONGITUDE"] == "4.9041"
assert configmap["data"]["WEATHER_POLL_INTERVAL_SECONDS"] == "600"
assert service["spec"]["type"] == "ClusterIP"
assert service["spec"]["ports"][0]["port"] == 9100

spec = deployment["spec"]["template"]["spec"]
assert deployment["spec"]["replicas"] == 1
assert spec["automountServiceAccountToken"] is False
assert spec["securityContext"]["runAsNonRoot"] is True
assert spec["securityContext"]["runAsUser"] == 1000
assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
assert spec["imagePullSecrets"] == [{"name": "weather-prometheus-exporter-ghcr"}]
container = spec["containers"][0]
image = container["image"]
# Keep the explicit source revision AND GHCR manifest digest; Kubernetes pulls by digest.
assert image == "ghcr.io/ivanversluis/weather-prometheus-exporter:sha-026a483@sha256:ebbccd049963cf99a037d0534578758a4c12b1b7a8b7f98640bad2c55e428742"
assert len(image.split("@sha256:")[1]) == 64
assert container["securityContext"]["readOnlyRootFilesystem"] is True
assert container["securityContext"]["allowPrivilegeEscalation"] is False
assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
assert "weather-prometheus-exporter-config" == container["envFrom"][0]["configMapRef"]["name"]
assert container["envFrom"][1]["secretRef"] == {
    "name": "weather-prometheus-exporter-location", "optional": True}
assert container["ports"][0]["containerPort"] == 9100
assert container["resources"]["limits"]["memory"] == "128Mi"

assert location["spec"]["secretStoreRef"] == {
    "kind": "ClusterSecretStore", "name": "vault-backend"}
assert location["spec"]["target"]["name"] == "weather-prometheus-exporter-location"
keys = {d["secretKey"]: d["remoteRef"] for d in location["spec"]["data"]}
assert set(keys) == {"WEATHER_LATITUDE", "WEATHER_LONGITUDE"}
for name in keys:
    assert keys[name] == {
        "key": "infra/home-exporters/weather-prometheus-exporter", "property": name}

assert registry["spec"]["target"]["template"]["type"] == "kubernetes.io/dockerconfigjson"
assert registry["spec"]["target"]["name"] == "weather-prometheus-exporter-ghcr"
assert all(d["remoteRef"]["key"] == "infra/argocd" for d in registry["spec"]["data"])
assert {d["remoteRef"]["property"] for d in registry["spec"]["data"]} == {
    "github-registry-firewall-manager_username", "github-registry-firewall-manager_token"}

# All policies are additive: the legacy allow-same-namespace MUST exclude weather
# or it bypasses the narrow weather-specific ingress rule.
deny_weather = general["spec"]["podSelector"]["matchExpressions"]
assert any(x.get("key") == "app" and x.get("operator") == "NotIn"
           and "weather-prometheus-exporter" in x.get("values", [])
           for x in deny_weather)
assert netpol["spec"]["podSelector"]["matchLabels"]["app"] == "weather-prometheus-exporter"
assert set(netpol["spec"]["policyTypes"]) == {"Ingress", "Egress"}
assert netpol["spec"]["ingress"] == [{
    "from": [{"namespaceSelector": {"matchLabels":
        {"kubernetes.io/metadata.name": "observability"}},
              "podSelector": {"matchLabels": {"app.kubernetes.io/name": "prometheus"}}}],
    "ports": [{"protocol": "TCP", "port": 9100}]}]
egress = netpol["spec"]["egress"]
assert len(egress) == 2
dns_ports = {(p["protocol"], p["port"]) for p in egress[0]["ports"]}
assert dns_ports == {("UDP", 53), ("TCP", 53)}
assert egress[1]["ports"] == [{"protocol": "TCP", "port": 443}]
cidr = egress[1]["to"][0]["ipBlock"]
assert cidr["cidr"] == "0.0.0.0/0"
assert {"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
        "169.254.0.0/16", "127.0.0.0/8"} <= set(cidr["except"])

prometheus = load_yaml(OBS / "prometheus/prometheus.yml")
weather_jobs = [j for j in prometheus["scrape_configs"]
                if j["job_name"] == "weather-prometheus-exporter"]
assert len(weather_jobs) == 1
job = weather_jobs[0]
assert job["scrape_interval"] == "15m"
assert job["scrape_timeout"] == "10s"
assert job["static_configs"][0]["targets"] == [
    "weather-prometheus-exporter.home-exporters.svc.cluster.local:9100"]

print("PASS: Weather exporter: 15m scrape, Vault/registry wiring, isolated NetPol, Prometheus scrape contract")
