#!/usr/bin/env python3
"""Offline Homelable integration regression checks (requires PyYAML)."""
from pathlib import Path
import ipaddress
import json
import re
import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "infra/homelable"


def read(path):
    return yaml.safe_load((ROOT / path).read_text())


def documents(path):
    return list(yaml.safe_load_all((ROOT / path).read_text()))


def named(path, kind, name):
    return next(d for d in documents(path)
                if d["kind"] == kind and d["metadata"]["name"] == name)


base = "infra/homelable/"
kust = read(base + "kustomization.yaml")
objects = [d for path in kust["resources"] for d in documents(base + path)]
for generator in kust["configMapGenerator"]:
    for filename in generator["files"]:
        assert (BASE / filename).is_file()
assert len({(d["kind"], d["metadata"]["name"]) for d in objects}) == len(objects)
assert not any("mcp" in d["metadata"]["name"] for d in objects)
deploys = {d["metadata"]["name"]: d for d in objects if d["kind"] == "Deployment"}
services = {d["metadata"]["name"]: d for d in objects if d["kind"] == "Service"}
assert set(deploys) == set(services) == {"homelable-backend", "homelable-frontend"}
for name, deployment in deploys.items():
    pod = deployment["spec"]["template"]
    spec = pod["spec"]
    assert spec["automountServiceAccountToken"] is False
    assert not spec.get("hostNetwork", False)
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert services[name]["spec"]["selector"] == pod["metadata"]["labels"]
    assert services[name]["spec"]["type"] == "ClusterIP"
    container = spec["containers"][0]
    assert re.search(r":\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$", container["image"])
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert services[name]["spec"]["ports"][0]["targetPort"] == container["ports"][0]["name"]

backend = deploys["homelable-backend"]
assert backend["spec"]["replicas"] == 1
assert backend["spec"]["strategy"]["type"] == "Recreate"
env = {e["name"]: e for e in backend["spec"]["template"]["spec"]["containers"][0]["env"]}
assert env["AUTH_MODE"]["value"] == "oidc"
assert env["OIDC_COOKIE_SECURE"]["value"] == "true"
assert env["OIDC_REDIRECT_URI"]["value"] == "https://homelable.${DOMAIN}/api/v1/auth/oidc/callback"
for name in ("MCP_SERVICE_KEY", "LIVEVIEW_KEY", "DOCS_VIEW_KEY", "GIT_SYNC_REPO_URL"):
    assert env[name]["value"] == ""
assert env["STATUS_CHECKER_ENABLED"]["value"] == "false"
pvc = read(base + "pvc.yaml")
assert pvc["spec"]["storageClassName"] == "longhorn-worker"
for document in (pvc, read(base + "namespace.yaml")):
    assert document["metadata"]["annotations"]["kustomize.toolkit.fluxcd.io/prune"] == "disabled"
secret = read(base + "externalsecret.yaml")
mappings = {d["secretKey"]: d["remoteRef"] for d in secret["spec"]["data"]}
assert secret["spec"]["secretStoreRef"]["name"] == "vault-backend"
assert mappings == {
    "OIDC_CLIENT_ID": {"key": "infra/homelable", "property": "OAUTH_CLIENT_ID"},
    "OIDC_CLIENT_SECRET": {"key": "infra/homelable", "property": "OAUTH_CLIENT_SECRET"},
    "SECRET_KEY": {"key": "infra/homelable-runtime", "property": "SECRET_KEY"},
    "HOMEPAGE_API_KEY": {"key": "infra/homelable-runtime", "property": "HOMEPAGE_API_KEY"},
}
for name in mappings:
    assert env[name]["valueFrom"]["secretKeyRef"] == {"name": "homelable-secrets", "key": name}

scan = named(base + "networkpolicy.yaml", "NetworkPolicy", "allow-device-lan-discovery")["spec"]
assert scan["podSelector"]["matchLabels"] == {"app": "homelable-backend"}
ranges = {peer["ipBlock"]["cidr"] for peer in scan["egress"][0]["to"]}
assert ranges == set(json.loads(env["SCANNER_RANGES"]["value"]))
assert ranges == {"192.168.21.0/24", "192.168.201.0/24"}
assert all(ipaddress.ip_network(cidr).prefixlen == 24 for cidr in ranges)
for peer in scan["egress"][0]["to"]:
    assert not ipaddress.ip_network("172.16.20.0/24").overlaps(ipaddress.ip_network(peer["ipBlock"]["cidr"]))

ingress = named(base + "ingress.yaml", "Ingress", "homelable")
plugin = named(base + "ingress.yaml", "KongPlugin", "homelable-lan-only")
assert ingress["metadata"]["annotations"]["konghq.com/plugins"] == plugin["metadata"]["name"]
assert ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]["name"] == "homelable-frontend"
assert plugin["plugin"] == "ip-restriction"
assert "0.0.0.0/0" not in plugin["config"]["allow"]
assert "homelable.${DOMAIN}" in (ROOT / "platform/networking/coredns/coredns-configmap.yaml").read_text()
assert "homelable.${var.domain}" not in (ROOT / "automation/infra-as-code/terraform/deployments/tunnel.tf").read_text()
flux = read("compute/eliteboxes/infra/homelable-kustomization.yaml")
assert flux["spec"]["force"] is False and flux["spec"]["wait"] is True
assert flux["spec"]["path"] == "./infra/homelable"
assert "homelable-kustomization.yaml" in read("compute/eliteboxes/infra/kustomization.yaml")["resources"]

hp = named("workloads/apps/homepage/homepage-externalsecret.yaml", "ExternalSecret", "homepage-homelable")
assert hp["spec"]["data"] == [{"secretKey": "api-key", "remoteRef": mappings["HOMEPAGE_API_KEY"]}]
hp_config = yaml.safe_load(read("workloads/apps/homepage/homepage-configmap.yaml")["data"]["services.yaml"])
card = next(item["Homelable"] for group in hp_config
            for item in group.get("Infrastructure", []) if "Homelable" in item)
assert card["widget"]["headers"]["X-API-Key"] == "{{HOMEPAGE_VAR_HOMELABLE_API_KEY}}"
gatus = yaml.safe_load(read("platform/observability/monitoring/gatus/gatus-configmap-config.yaml")["data"]["35-infra-internal.yaml"])
assert gatus["endpoints"][0]["url"] == "https://homelable.${DOMAIN}/api/v1/health"
assert "dns-resolver" not in gatus["endpoints"][0]["client"]
print("PASS: Homelable deployment, persistence, authentication, secrets, scan scope, internal route and monitoring contracts")
