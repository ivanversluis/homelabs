"""Offline regression tests. Never call a real kubectl or Vault endpoint."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

OIDC = Path(__file__).resolve().parents[3] / "infra/vault/oidc"
MOCK = r'''#!/usr/bin/env python3
import base64, json, os, sys
from pathlib import Path
p = Path(os.environ["MOCK_STATE"])
s = json.loads(p.read_text())
a = sys.argv[1:]
def result(data): print(json.dumps({"data": data}))
if a[:4] != ["--context", "test-context", "-n", "vault"]:
    if a[:4] == ["--context", "test-context", "-n", "flux-system"]:
        print(base64.b64encode(b"example.invalid").decode())
        sys.exit(0)
    sys.exit("unexpected context")
cmd = a[a.index("--") + 2:]
if cmd[0] == "status":
    print(json.dumps({"initialized": True, "sealed": False, "ha_enabled": True, "is_self": True, "storage_type": "raft"}))
elif cmd[:2] == ["token", "lookup"]:
    result({"policies": s["caller"]})
elif cmd == ["read", "-format=json", "auth/oidc/config"]:
    result({"default_role": "homelab", "oidc_client_id": "test-client"})
elif cmd == ["list", "-format=json", "auth/oidc/role"]:
    print(json.dumps(list(s["roles"])))
elif cmd[:2] == ["read", "-format=json"] and cmd[2].startswith("auth/oidc/role/"):
    name = cmd[2].split("/")[-1]
    if name not in s["roles"]: sys.exit(2)
    result(s["roles"][name])
elif cmd == ["policy", "list", "-format=json"]:
    print(json.dumps(list(s["policies"])))
elif cmd[:2] == ["policy", "read"]:
    print(s["policies"][cmd[2]])
elif cmd[:2] == ["policy", "write"]:
    s["policies"][cmd[2]] = sys.stdin.read()
    s["writes"].append(cmd[2])
    p.write_text(json.dumps(s))
elif cmd[0] == "write" and cmd[1].startswith("auth/oidc/role/"):
    name = cmd[1].split("/")[-1]
    role = json.load(sys.stdin)
    for k in ("token_ttl", "token_max_ttl", "token_explicit_max_ttl"):
        role[k] = int(role[k].removesuffix("s"))
    s["roles"][name] = role
    s["writes"].append(name)
    p.write_text(json.dumps(s))
else:
    sys.exit("unexpected mocked command")
'''

class Elevation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        mock = root / "kubectl"
        mock.write_text(MOCK)
        mock.chmod(0o700)
        self.state = root / "state.json"
        self.original = {"role_type": "oidc", "user_claim": "sub", "groups_claim": "groups",
                         "bound_audiences": ["test-client"], "bound_claims": {"groups": ["Vault Admins", "Vault Readers"]},
                         "allowed_redirect_uris": ["https://vault.example.invalid/ui/vault/auth/oidc/oidc/callback",
                                                   "http://localhost:8250/oidc/callback"]}
        self.save({"caller": ["root"], "roles": {"homelab": self.original},
                   "policies": {}, "writes": []})
        self.env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", CTX="test-context",
                        ACTIVE="vault-0", MOCK_STATE=str(self.state))

    def load(self):
        return json.loads(self.state.read_text())

    def save(self, data):
        self.state.write_text(json.dumps(data))

    def invoke(self, mode, confirmation="", ok=True):
        result = subprocess.run(["bash", str(OIDC / "configure-operator.sh"), mode],
                                input=confirmation + "\n", text=True, capture_output=True,
                                env=self.env, timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertEqual(self.load()["roles"]["homelab"], self.original)
        return self.load()

    def test_admin_probe_has_no_policy_write(self):
        state = self.invoke("--admin-probe", "APPLY-ADMIN-PROBE")
        self.assertEqual(state["writes"], ["platform-admin-probe"])
        role = state["roles"]["platform-admin-probe"]
        self.assertEqual(role["token_policies"], [])
        self.assertEqual(role["token_explicit_max_ttl"], 300)
        self.assertEqual(role["bound_claims"], {"groups": ["Vault Admins"], "entitlements": ["Vault Platform Admin"]})

    def test_enable_admin_requires_correct_probe_and_confirmation(self):
        self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN", ok=False)
        self.assertFalse(self.load()["writes"])
        self.invoke("--probe", "APPLY-PROBE")
        self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN", ok=False)
        self.invoke("--admin-probe", "APPLY-ADMIN-PROBE")
        self.invoke("--enable-admin", "ENABLE-OPERATOR", ok=False)
        self.assertFalse(self.load()["policies"])
        state = self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN")
        role = state["roles"]["platform-admin"]
        self.assertEqual(role["token_policies"], ["homelab-oidc-platform-admin"])
        self.assertEqual(role["token_explicit_max_ttl"], 900)
        self.assertEqual(role["bound_claims"]["entitlements"], ["Vault Platform Admin"])
        self.assertEqual(state["policies"]["homelab-oidc-platform-admin"],
                         (OIDC / "platform-admin.hcl").read_text())
        self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN", ok=False)
        self.assertEqual(self.load(), state)

    def test_wrong_probe_entitlement_fails(self):
        state = self.invoke("--admin-probe", "APPLY-ADMIN-PROBE")
        state["roles"]["platform-admin-probe"]["bound_claims"]["entitlements"] = ["Vault Platform Operator"]
        self.save(state)
        self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN", ok=False)
        self.assertEqual(self.load(), state)

    def test_existing_policy_mismatch_fails(self):
        state = self.invoke("--admin-probe", "APPLY-ADMIN-PROBE")
        state["policies"]["homelab-oidc-platform-admin"] = "unexpected"
        self.save(state)
        self.invoke("--enable-admin", "ENABLE-PLATFORM-ADMIN", ok=False)
        self.assertEqual(self.load(), state)

    def test_original_operator_flow_unchanged(self):
        self.invoke("--probe", "APPLY-PROBE")
        state = self.invoke("--enable", "ENABLE-OPERATOR")
        role = state["roles"]["platform-operator"]
        self.assertEqual(role["bound_claims"]["entitlements"], ["Vault Platform Operator"])
        self.assertEqual(role["token_policies"], ["homelab-oidc-operator"])
        self.assertEqual(role["token_explicit_max_ttl"], 900)
        self.assertNotIn("platform-admin", state["roles"])

    def test_no_root_no_writes(self):
        state = self.load()
        state["caller"] = ["default"]
        self.save(state)
        self.invoke("--admin-probe", "APPLY-ADMIN-PROBE", ok=False)
        self.assertFalse(self.load()["writes"])

    def test_declined_probe_no_writes(self):
        self.invoke("--admin-probe", "no", ok=False)
        self.assertFalse(self.load()["writes"])

if __name__ == "__main__":
    unittest.main()
