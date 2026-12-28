"""Offline contract checks; the live authorization matrix is in the runbook."""
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import socket
import time
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "infra/kubernetes-cli"
HEADLAMP = ROOT / "infra/headlamp"
TF = ROOT / "automation/infra-as-code/terraform"
HEADLAMP_ISSUER = "https://auth.example.invalid/application/o/headlamp/"
CLI_ISSUER = "https://auth.example.invalid/application/o/kubernetes-cli/"


def read_yaml(path):
    return yaml.safe_load(path.read_text())


def render(headlamp=HEADLAMP_ISSUER, cli=CLI_ISSUER, headlamp_id="web-client", cli_id="native-client"):
    return subprocess.run(
        ["jq", "-n", "--arg", "headlamp_issuer", headlamp, "--arg", "cli_issuer", cli,
         "--arg", "headlamp_client_id", headlamp_id, "--arg", "cli_client_id", cli_id,
         "-f", str(CLI / "authentication-config.jq")],
        capture_output=True, text=True, check=False,
    )


class OidcContract(unittest.TestCase):
    def test_flux_includes_both_sets(self):
        resources = read_yaml(ROOT / "infra/kustomization.yaml")["resources"]
        self.assertIn("headlamp/", resources)
        self.assertIn("kubernetes-cli/", resources)
        self.assertIn("oidc-viewer-binding.yaml", read_yaml(HEADLAMP / "kustomization.yaml")["resources"])
        self.assertIn("oidc-admin-binding.yaml", read_yaml(HEADLAMP / "kustomization.yaml")["resources"])
        self.assertEqual(set(read_yaml(CLI / "kustomization.yaml")["resources"]), {
            "kubernetes-cli-oidc-admin-binding.yaml", "kubernetes-cli-oidc-viewer-binding.yaml",
        })

    def test_explicit_groups_only(self):
        expected = [
            (HEADLAMP / "oidc-admin-binding.yaml", "headlamp-oidc-admin", "cluster-admin", "Headlamp Admins"),
            (HEADLAMP / "oidc-viewer-binding.yaml", "headlamp-oidc-viewer", "view", "Headlamp Viewers"),
            (CLI / "kubernetes-cli-oidc-admin-binding.yaml", "kubernetes-cli-oidc-admin", "cluster-admin", "oidc:kubernetes-cli:Kubernetes CLI Admins"),
            (CLI / "kubernetes-cli-oidc-viewer-binding.yaml", "kubernetes-cli-oidc-viewer", "view", "oidc:kubernetes-cli:Kubernetes CLI Viewers"),
        ]
        for path, name, role, group in expected:
            with self.subTest(path=path.name):
                obj = read_yaml(path)
                self.assertEqual(obj["kind"], "ClusterRoleBinding")
                self.assertEqual(obj["metadata"]["name"], name)
                self.assertEqual(obj["roleRef"], {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": role})
                self.assertEqual(obj["subjects"], [{"apiGroup": "rbac.authorization.k8s.io", "kind": "Group", "name": group}])

    def test_distinct_issuers_audiences_and_mappings(self):
        result = render()
        self.assertEqual(result.returncode, 0, result.stderr)
        obj = json.loads(result.stdout)
        self.assertEqual(obj["apiVersion"], "apiserver.config.k8s.io/v1")
        self.assertEqual(obj["kind"], "AuthenticationConfiguration")
        headlamp, cli = obj["jwt"]
        self.assertEqual(headlamp["issuer"], {"url": HEADLAMP_ISSUER, "audiences": ["web-client"]})
        self.assertEqual(cli["issuer"], {"url": CLI_ISSUER, "audiences": ["native-client"]})
        self.assertEqual(headlamp["claimMappings"]["username"], {"claim": "preferred_username", "prefix": HEADLAMP_ISSUER + "#"})
        self.assertEqual(headlamp["claimMappings"]["groups"], {"claim": "groups", "prefix": ""})
        self.assertEqual(cli["claimMappings"]["groups"], {"claim": "groups", "prefix": "oidc:kubernetes-cli:"})
        self.assertEqual(cli["claimMappings"]["uid"], {"claim": "sub"})
        self.assertNotIn("claimValidationRules", cli)
        self.assertIn({
            "expression": "user.groups.exists(g, g == 'oidc:kubernetes-cli:Kubernetes CLI Admins' || g == 'oidc:kubernetes-cli:Kubernetes CLI Viewers')",
            "message": "Kubernetes CLI group required",
        }, cli["userValidationRules"])
        self.assertIn("oidc:kubernetes-cli:", headlamp["userValidationRules"][1]["expression"])


    @unittest.skipUnless(os.environ.get("KUBE_APISERVER_BINARY"), "requires verified kube-apiserver binary")
    def test_runtime_cel_compilation(self):
        # A standalone process with synthetic loopback issuers and no working
        # etcd. OIDC initialization is reached only after strict config/CEL
        # validation; this is a compilation test, not a readiness test.
        binary = str(Path(os.environ["KUBE_APISERVER_BINARY"]).resolve(strict=True))
        result = render(headlamp="https://127.0.0.1:1/application/o/headlamp/",
                        cli="https://127.0.0.1:1/application/o/kubernetes-cli/")
        self.assertEqual(result.returncode, 0, result.stderr)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            config = folder / "authentication.json"
            config.write_text(result.stdout)
            key = folder / "sa.key"
            subprocess.run(["openssl", "genrsa", "-out", str(key), "2048"],
                           check=True, capture_output=True)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            args = [
                binary, "--authentication-config=" + str(config),
                "--etcd-servers=http://127.0.0.1:1",
                "--bind-address=127.0.0.1", "--advertise-address=127.0.0.1",
                "--secure-port=" + str(port), "--cert-dir=" + str(folder / "certs"),
                "--service-account-issuer=https://kubernetes.default.svc.cluster.local",
                "--service-account-signing-key-file=" + str(key),
                "--service-account-key-file=" + str(key),
                "--service-cluster-ip-range=10.96.0.0/12",
                "--authorization-mode=Node,RBAC", "--anonymous-auth=false",
                "--endpoint-reconciler-type=none",
            ]
            env = {**os.environ, "NO_PROXY": "127.0.0.1,localhost",
                   "no_proxy": "127.0.0.1,localhost", "GOMAXPROCS": "2"}
            log = folder / "api.log"
            with log.open("wb") as stream:
                proc = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT, env=env)
                try:
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        output = log.read_text(errors="replace")
                        self.assertNotIn("invalid authentication configuration", output)
                        if "oidc authenticator: initializing plugin" in output:
                            break
                        if proc.poll() is not None:
                            self.fail(output)
                        time.sleep(0.1)
                    else:
                        self.fail("OIDC initialization not reached:\n" + log.read_text(errors="replace"))
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

    def test_reject_invalid_issuer_or_client(self):
        for args in [
            {"headlamp": HEADLAMP_ISSUER.replace("https:", "http:")},
            {"cli": HEADLAMP_ISSUER},
            {"cli": CLI_ISSUER.replace("auth.", "other.")},
            {"headlamp_id": ""},
            {"cli_id": "web-client"},
        ]:
            with self.subTest(args=args):
                self.assertNotEqual(render(**args).returncode, 0)

    def test_runbook_shell_syntax(self):
        blocks = re.findall(r"~~~bash\n(.*?)\n~~~", (CLI / "README.md").read_text(), re.S)
        self.assertGreater(len(blocks), 10)
        for i, block in enumerate(blocks):
            with self.subTest(block=i):
                result = subprocess.run(["bash", "-n"], input=block, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_manual_static_manifest_stage(self):
        blocks = re.findall(r"~~~bash\n(.*?)\n~~~", (CLI / "README.md").read_text(), re.S)
        stage = next(block for block in blocks if block.startswith("sed -E")).split("\ndiff -u", 1)[0]
        with tempfile.TemporaryDirectory() as work:
            old = Path(work) / "kube-apiserver.yaml"
            old.write_text(
                "apiVersion: v1\nkind: Pod\nspec:\n  containers:\n  - command:\n"
                "    - kube-apiserver\n    - --authorization-mode=Node,RBAC\n"
                "    - --oidc-issuer-url=https://auth.example.invalid/application/o/headlamp/\n"
                "    - --oidc-client-id=web-client\n    - --oidc-username-claim=preferred_username\n"
                "    - --oidc-groups-claim=groups\n    - --secure-port=6443\n"
            )
            subprocess.run(["bash", "-e", "-c", stage], env={**os.environ, "BACKUP": work}, check=True)
            result = read_yaml(Path(work) / "kube-apiserver-next.yaml")
            self.assertEqual(result["spec"]["containers"][0]["command"], [
                "kube-apiserver", "--authorization-mode=Node,RBAC",
                "--authentication-config=/etc/kubernetes/pki/oidc/authentication.json", "--secure-port=6443",
            ])


    @unittest.skipUnless(shutil.which("kubectl"), "requires kubectl")
    def test_device_config_conversion(self):
        blocks = re.findall(r"~~~bash\n(.*?)\n~~~", (CLI / "README.md").read_text(), re.S)
        block = next(b for b in blocks if b.startswith('DEV="$HOME/.kube/kubernetes-cli-device.json"'))
        conversion = block.split('\nkubectl --kubeconfig="$DEV" auth whoami', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / ".kube"
            folder.mkdir()
            source = folder / "kubernetes-cli-oidc.json"
            original = {
                "apiVersion": "v1", "kind": "Config",
                "clusters": [{"name": "test", "cluster": {"server": "https://cluster.example.invalid"}}],
                "users": [{"name": "kubernetes-cli-oidc", "user": {"exec": {
                    "apiVersion": "client.authentication.k8s.io/v1",
                    "interactiveMode": "IfAvailable",
                    "command": "kubectl",
                    "args": ["oidc-login", "get-token", "--oidc-issuer-url=" + CLI_ISSUER,
                             "--oidc-client-id=native-client", "--oidc-extra-scope=offline_access",
                             "--grant-type=authcode", "--listen-address=127.0.0.1:8000",
                             "--oidc-redirect-url=http://localhost:8000", "--oidc-pkce-method=S256",
                             "--skip-open-browser"],
                }}}],
                "contexts": [{"name": "test", "context": {"cluster": "test", "user": "kubernetes-cli-oidc"}}],
                "current-context": "test",
            }
            # kubectl config writes YAML even when the filename ends in .json.
            source.write_text(yaml.safe_dump(original))
            original_text = source.read_text()
            discovery = next(b for b in blocks if b.startswith('NEW="$HOME/.kube/kubernetes-cli-oidc.json"')
                             and "device_authorization_endpoint" in b)
            issuer_only = discovery.split(" &&\ncurl", 1)[0] + '\nprintf "%s\\n" "$CLI_ISSUER"'
            issuer = subprocess.run(["bash", "-e", "-c", issuer_only],
                                    env={**os.environ, "HOME": work},
                                    check=True, capture_output=True, text=True)
            self.assertEqual(issuer.stdout.strip(), CLI_ISSUER)
            subprocess.run(["bash", "-e", "-c", conversion],
                           env={**os.environ, "HOME": work, "NEW": str(source)}, check=True)
            result = json.loads((folder / "kubernetes-cli-device.json").read_text())
            self.assertEqual(source.read_text(), original_text)
            self.assertEqual(result["clusters"], original["clusters"])
            self.assertEqual(result["contexts"], original["contexts"])
            self.assertEqual(result["users"][0]["user"]["exec"]["args"], [
                "oidc-login", "get-token", "--oidc-issuer-url=" + CLI_ISSUER,
                "--oidc-client-id=native-client", "--oidc-extra-scope=offline_access",
                "--grant-type=device-code", "--skip-open-browser",
                "--token-cache-dir=" + work + "/.kube/cache/oidc-login-device",
            ])

    def test_native_client_contract(self):
        native = (TF / "deployments/kubernetes-cli/main.tf").read_text()
        generic = (TF / "modules/authentik-oidc/main.tf").read_text()
        variables = (TF / "modules/authentik-oidc/variables.tf").read_text()
        self.assertIn('client_type = "public"', native)
        self.assertIn('["http://localhost:8000"]', native)
        self.assertIn('["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:device_code"]', native)
        self.assertIn('scope-offline_access', native)
        self.assertIn("bind_groups_to_application = true", native)
        self.assertRegex(generic, r"client_type\s*=\s*var\.client_type")
        self.assertRegex(variables, r'(?s)variable "client_type".*?default\s*=\s*"confidential"')
        self.assertNotIn("cloudflare-published-app", native)
        self.assertNotIn("vault-app-secret", native)
        self.assertNotIn("client_secret", native)


if __name__ == "__main__":
    unittest.main()
