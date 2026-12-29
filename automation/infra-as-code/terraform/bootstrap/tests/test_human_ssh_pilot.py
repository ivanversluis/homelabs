"""Offline contract checks for the separately approved human SSH pilot."""
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[5]
TF = ROOT / "automation/infra-as-code/terraform"
MFA = (TF / "modules/authentik-ssh-mfa/main.tf").read_text()
SIGNER = (TF / "modules/vault-human-ssh/main.tf").read_text()
COMPOSITION = (TF / "compositions/human-ssh/main.tf").read_text()
PILOT = (ROOT / "automation/ansible/playbooks/103-termix-human-ssh-pilot.yml").read_text()


class Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, **filters):
        rows = self.rows
        for key, value in filters.items():
            if key == "device_type__isnull":
                rows = [row for row in rows if (row["device_type_id"] is None) == value]
            elif key == "device_type_id__in":
                rows = [row for row in rows if row["device_type_id"] in value]
            else:
                rows = [row for row in rows if row[key] == value]
        return Query(rows)

    def exists(self):
        return bool(self.rows)


class HumanSSHPilot(unittest.TestCase):
    def test_isolated_privileged_root(self):
        root = (TF / "privileged/vault-ssh/main.tf").read_text()
        self.assertIn('source         = "../../compositions/human-ssh"', root)
        self.assertIn("skip_child_token = true", root)
        self.assertIn("token = var.authentik_token", root)
        self.assertIn("ephemeral   = true", (TF / "privileged/vault-ssh/variables.tf").read_text())
        self.assertNotIn("cloudflare", root)
        self.assertNotIn("vault-ssh", (TF / "deployments/main.tf").read_text())
        self.assertNotIn("ssh-human-signer", (TF / "bootstrap/terraform-semaphore.hcl").read_text())
        self.assertNotIn("oidc-ssh", (TF / "bootstrap/terraform-semaphore.hcl").read_text())
        self.assertIn('source                    = "../../modules/authentik-oidc"', COMPOSITION)
        self.assertIn('bind_groups_to_application = true', COMPOSITION)
        self.assertIn('sub_mode                  = "user_uuid"', COMPOSITION)
        self.assertIn('grant_types               = ["authorization_code"]', COMPOSITION)
        self.assertIn('/plugin-api/vault/oidc/callback"', COMPOSITION)
        self.assertNotIn("/plugin-assets/", COMPOSITION)
        self.assertNotIn("cloudflare", COMPOSITION.lower().replace("cloudflare/eso", ""))

    def test_both_factors_no_skip(self):
        self.assertEqual(MFA.count("not_configured_action"), 2)
        self.assertEqual(len(re.findall(r'not_configured_action\s*= "deny"', MFA)), 2)
        self.assertEqual(len(re.findall(r'last_auth_threshold\s*= "seconds=0"', MFA)), 2)
        self.assertRegex(MFA, r'device_classes\s*= \["totp"\]')
        self.assertRegex(MFA, r'device_classes\s*= \["webauthn"\]')
        self.assertRegex(MFA, r'webauthn_user_verification\s*= "required"')
        self.assertRegex(MFA, r'webauthn_allowed_device_types\s*= local.allowed_aaguids')
        self.assertRegex(MFA, r'failure_result\s*= false')
        self.assertRegex(MFA, r'order\s*= 10')
        self.assertRegex(MFA, r'order\s*= 20')

    def test_flow_denies_unclassified_or_missing_keys(self):
        # Exercise the actual policy body, with an in-memory stand-in for the
        # Authentik queryset. The real stage/API behavior still requires pilot.
        import textwrap

        expr = MFA.split("<<-PYTHON\n", 1)[1].split("\n  PYTHON", 1)[0]
        expr = textwrap.dedent(expr).replace('${jsonencode(local.allowed_aaguids)}', '["approved"]')
        expr = "\n".join(line for line in expr.splitlines() if not line.startswith("from "))
        namespace = {}
        exec("def policy(request, WebAuthnDevice):\n" + textwrap.indent(expr, "    "), namespace)
        user = SimpleNamespace(is_authenticated=True)

        def evaluate(types, authenticated=True):
            user.is_authenticated = authenticated
            rows = [{"user": user, "confirmed": True, "device_type_id": t} for t in types]
            return namespace["policy"](SimpleNamespace(user=user), SimpleNamespace(objects=Query(rows)))

        self.assertTrue(evaluate(["approved"]))
        self.assertTrue(evaluate(["approved", "platform"]))
        self.assertFalse(evaluate(["approved", None]))
        self.assertFalse(evaluate([None]))
        self.assertFalse(evaluate(["platform"]))
        self.assertFalse(evaluate([]))
        self.assertFalse(evaluate(["approved"], authenticated=False))

    def test_single_use_and_bounded_principal(self):
        for needle in (
            'path                      = "ssh-human-signer"',
            'path                = "oidc-ssh"',
            'principal = "termix-human-pilot"',
            'ttl                      = "15m"',
            'max_ttl                  = "15m"',
            'allow_empty_principals   = false',
            'allow_host_certificates  = false',
            'allowed_users            = local.principal',
            'bound_subject           = var.pilot_subject',
            'bound_claims            = { groups = var.access_group }',
            'token_num_uses          = 1',
            'token_explicit_max_ttl  = 120',
            'token_no_default_policy = true',
            'required_parameters = ["public_key", "cert_type", "valid_principals"]',
            'allowed_extensions       = "permit-pty"',
        ):
            self.assertIn(needle, SIGNER)
        self.assertNotIn("ssh-client-signer", SIGNER)
        self.assertNotIn("private_key =", SIGNER)
        self.assertEqual(SIGNER.count("capabilities ="), 1)
        self.assertEqual(SIGNER.count("prevent_destroy = true"), 6)

    def test_pilot_install_and_rollback(self):
        self.assertIn("ansible_play_hosts_all | length == 1", PILOT)
        self.assertIn("ansible_os_family == 'Debian'", PILOT)
        self.assertIn("termix_human_ssh_pilot_user not in ['root', 'ansible']", PILOT)
        self.assertIn("Match User {{ termix_human_ssh_pilot_user }}", PILOT)
        self.assertIn("Match all", PILOT)
        self.assertIn("pilot_before.results[1].stdout == pilot_after.results[1].stdout", PILOT)
        self.assertIn("pilot_before.results[2].stdout == pilot_after.results[2].stdout", PILOT)
        self.assertIn("rescue:", PILOT)
        self.assertIn("when: not item.stat.exists", PILOT)
        self.assertNotIn("state: restarted", PILOT)
        self.assertNotIn("PasswordAuthentication no", PILOT)


if __name__ == "__main__":
    unittest.main()
