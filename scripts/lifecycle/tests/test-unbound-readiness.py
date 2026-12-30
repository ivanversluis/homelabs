#!/usr/bin/env python3
"""Exercise the actual Unbound readiness command against representative drill output."""
import hashlib
import ipaddress
import os
from pathlib import Path
import subprocess
import tempfile
import yaml

release = yaml.safe_load(Path("services/dns/unbound/k8s/unbound-deployment.yaml").read_text())
containers = release["spec"]["template"]["spec"]["containers"]
resolver = next(container for container in containers if container["name"] == "unbound")
readiness = resolver["readinessProbe"]
assert readiness["periodSeconds"] == 30
assert readiness["timeoutSeconds"] == 10
assert readiness["failureThreshold"] == 2
assert resolver["livenessProbe"]["periodSeconds"] == 30
command = readiness["exec"]["command"]

# Keep the encrypted forwarders aligned with the explicit egress allowlist.
root = Path("services/dns/unbound/k8s")
config = yaml.safe_load((root / "unbound-configmap.yaml").read_text())["data"]["unbound.conf"]
forwarders = set()
for line in config.splitlines():
    if line.strip().startswith("forward-addr:"):
        address, endpoint = line.split("forward-addr:", 1)[1].strip().split("@", 1)
        port, hostname = endpoint.split("#", 1)
        assert port == "853" and hostname
        forwarders.add(ipaddress.ip_address(address))
policy = next(doc for doc in yaml.safe_load_all((root / "dns-netpol.yaml").read_text())
              if doc and doc["metadata"]["name"] == "allow-egress-dot-upstreams")
allowed = set()
for rule in policy["spec"]["egress"]:
    assert rule["ports"] == [{"protocol": "TCP", "port": 853}]
    for peer in rule["to"]:
        network = ipaddress.ip_network(peer["ipBlock"]["cidr"])
        assert network.version == 4 and network.prefixlen == 32
        allowed.add(network.network_address)
assert forwarders and forwarders == allowed
assert "forward-tls-upstream: yes" in config
assert "do-ip6: no" in config
assert "do-ip4: yes" in config
assert "interface: 0.0.0.0" in config
assert not any(line.strip().startswith("interface:") and ":" in line.split("interface:", 1)[1]
               for line in config.splitlines())
assert "access-control: ::0/0 allow" not in config
assert release["spec"]["template"]["metadata"]["annotations"]["checksum/unbound-config"] == hashlib.sha256(
    (root / "unbound-configmap.yaml").read_bytes()).hexdigest()
assert release["spec"]["strategy"]["rollingUpdate"]["maxUnavailable"] == 0

header = ";; ->>HEADER<<- opcode: QUERY, rcode: "
answer = "example.com. 300 IN A 192.0.2.1\n"
cases = [
    (header + "NOERROR, id: 1\n;; ANSWER SECTION:\n" + answer, 0, True),
    (header + "SERVFAIL, id: 1\n;; ANSWER SECTION:\n" + answer, 0, False),
    (header + "NOERROR, id: 1\n;; ANSWER SECTION:\n;; ADDITIONAL SECTION:\n" + answer, 0, False),
    (header + "NXDOMAIN, id: 1\n;; ANSWER SECTION:\n", 0, False),
    ("", 1, False),
]
with tempfile.TemporaryDirectory() as work:
    stub = Path(work) / "drill"
    stub.write_text('#!/bin/sh\nprintf "%s" "$FIXTURE"\nexit "$CODE"\n')
    stub.chmod(0o755)
    for result, code, expected in cases:
        env = dict(os.environ, PATH=work + ":" + os.environ["PATH"], FIXTURE=result, CODE=str(code))
        actual = subprocess.run(command, env=env, timeout=5).returncode == 0
        if actual != expected:
            raise SystemExit(f"unexpected readiness result for {result!r}: {actual}")
print("Unbound readiness fixtures passed (5 cases).")
