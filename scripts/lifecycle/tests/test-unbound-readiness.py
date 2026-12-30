#!/usr/bin/env python3
"""Exercise the actual Unbound readiness command against representative drill output."""
import os
from pathlib import Path
import subprocess
import tempfile
import yaml

release = yaml.safe_load(Path("services/dns/unbound/k8s/unbound-deployment.yaml").read_text())
command = release["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["exec"]["command"]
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
