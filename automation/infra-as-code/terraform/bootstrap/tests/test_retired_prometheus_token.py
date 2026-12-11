"""Prevent reintroducing the retired static Vault token into Terraform inputs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BOOTSTRAP = Path(__file__).resolve().parents[1]
ROOT = BOOTSTRAP.parents[3]
OLD = "vault_prometheus_metrics_token"

FAKE = '''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
root = pathlib.Path(os.environ["FAKE_ROOT"])
data = sys.stdin.read().split("\\n", 1)[1]
with (root / "calls").open("a") as f:
    f.write(" ".join(args) + "\\n")
if "get" in args and "infra/gatus" in args:
    print(json.dumps({"data": {"data": {"DISCORD_WEBHOOK_URL": "fixture-webhook"}}}))
elif "get" in args and "infra/terraform" in args:
    if not (root / "payload.json").exists():
        sys.exit(2)
    print(json.dumps({"data": {"data": json.loads((root / "payload.json").read_text())}}))
elif "put" in args and "infra/terraform" in args:
    (root / "payload.json").write_text(data)
else:
    sys.exit(3)
'''


class RetiredToken(unittest.TestCase):
    def test_no_static_input_in_deployments_or_semaphore(self):
        for path in [
            "automation/infra-as-code/terraform/deployments/main.tf",
            "automation/infra-as-code/terraform/deployments/variables.tf",
            "automation/infra-as-code/terraform/deployments/vault/main.tf",
            "automation/infra-as-code/terraform/deployments/vault/variables.tf",
            "infra/semaphoreui/semaphoreui-terraform-env-externalsecret.yaml",
            "infra/semaphoreui/semaphoreui-helmrelease.yaml",
        ]:
            with self.subTest(path=path):
                self.assertNotIn(OLD, (ROOT / path).read_text())

    def test_seed_does_not_read_or_write_retired_token(self):
        required = [
            "domain", "authentik_url", "authentik_token",
            "cloudflare_api_token", "cloudflare_account_id",
            "cloudflare_tunnel_id", "cloudflare_team_name", "cloudflare_zone_id",
        ]
        for include_old in (False, True):
            with self.subTest(include_old=include_old), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                fake = root / "kubectl"
                fake.write_text(FAKE)
                fake.chmod(0o755)
                tfvars = root / "terraform.tfvars"
                values = {key: "fixture-value" for key in required}
                if include_old:
                    values[OLD] = "retired-fixture"
                tfvars.write_text("".join(f'{key} = "{value}"\n' for key, value in values.items()))
                result = subprocess.run(
                    ["bash", str(BOOTSTRAP / "seed-vault-from-tfvars.sh"), str(tfvars)],
                    env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}",
                         "FAKE_ROOT": tmp, "VAULT_TOKEN": "fixture-admin"},
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                payload = json.loads((root / "payload.json").read_text())
                self.assertNotIn(OLD, payload)
                self.assertEqual(set(payload), set(required) | {
                    "gatus_discord_webhook_url", "gatus_portainer_monitor_token",
                    "gatus_gitlab_monitor_token",
                })
                self.assertEqual(payload["gatus_discord_webhook_url"], "fixture-webhook")
                self.assertNotIn("infra/vault", (root / "calls").read_text())
                self.assertNotIn("retired-fixture", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
