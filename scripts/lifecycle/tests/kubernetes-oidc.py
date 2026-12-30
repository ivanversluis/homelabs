"""Synthetic lifecycle tests; no real control plane, credentials, or network."""
import base64
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "automation/ansible/scripts/kubernetes-oidc.py"
spec = importlib.util.spec_from_file_location("oidc", HELPER)
oidc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oidc)
RENDERER = (ROOT / "infra/kubernetes-cli/authentication-config.jq").read_text()
ISSUER = "https://idp.example.invalid/application/o/headlamp/"
CLI = ISSUER.replace("headlamp/", "kubernetes-cli/")
ID = "synthetic-web"
CLI_ID = "synthetic-cli"
LEGACY = ["--oidc-issuer-url=" + ISSUER, "--oidc-client-id=" + ID,
          "--oidc-username-claim=preferred_username", "--oidc-groups-claim=groups"]


def render():
    return json.loads(oidc.run(["jq", "-n", "--arg", "headlamp_issuer", ISSUER,
                               "--arg", "headlamp_client_id", ID,
                               "--arg", "cli_issuer", CLI, "--arg", "cli_client_id", CLI_ID,
                               RENDERER], "render failed"))


def pod(args):
    return {"metadata": {"name": "kube-apiserver", "uid": "synthetic-uid"},
            "spec": {"containers": [{"name": "kube-apiserver",
                                    "command": ["kube-apiserver", "--secure-port=6443"] + args,
                                    "volumeMounts": [{"name": "pki", "mountPath": "/etc/kubernetes/pki", "readOnly": True}]}],
                     "volumes": [{"name": "pki", "hostPath": {"path": "/etc/kubernetes/pki"}}]}}


def bindings():
    return [{"metadata": {"name": name},
             "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": role},
             "subjects": [{"apiGroup": "rbac.authorization.k8s.io", "kind": "Group", "name": group}]}
            for name, role, group in [
                ("headlamp-oidc-admin", "cluster-admin", "Headlamp Admins"),
                ("headlamp-oidc-viewer", "view", "Headlamp Viewers"),
                ("kubernetes-cli-oidc-admin", "cluster-admin", "oidc:kubernetes-cli:Kubernetes CLI Admins"),
                ("kubernetes-cli-oidc-viewer", "view", "oidc:kubernetes-cli:Kubernetes CLI Viewers")]]


def config(args):
    return yaml.safe_dump({"apiVersion": "kubeadm.k8s.io/v1beta4", "kind": "ClusterConfiguration",
                           "apiServer": {"extraArgs": args, "certSANs": ["example.invalid"]},
                           "networking": {"dnsDomain": "cluster.local"}})


class Contract(unittest.TestCase):
    def test_exact_vm_policy(self):
        items = list(yaml.safe_load_all((ROOT / "workloads/vms/debian-bookworm-kong-netpol.yaml").read_text()))
        selected = [x for x in items if x["metadata"]["name"] == "allow-debian-bookworm-egress-kong-https"]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["metadata"]["namespace"], "vms")
        self.assertEqual(selected[0]["spec"], {
            "podSelector": {"matchLabels": {"app": "debian-bookworm", "kubevirt.io": "virt-launcher"}},
            "policyTypes": ["Egress"],
            "egress": [{"to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kong"}},
                               "podSelector": {"matchLabels": {"app.kubernetes.io/name": "kong",
                                                               "app.kubernetes.io/component": "app"}}}],
                        "ports": [{"protocol": "TCP", "port": 8443}]}]})

    def test_legacy_to_structured_preserves_other_flags_and_spec(self):
        old = pod(LEGACY)
        new = oidc.staged_manifest(old, render())
        self.assertEqual(oidc.container(new)["command"], ["kube-apiserver", "--secure-port=6443", oidc.FLAG])
        self.assertEqual(new["spec"]["volumes"], old["spec"]["volumes"])
        self.assertEqual(oidc.container(old)["command"][2:], LEGACY)
        self.assertIn(oidc.REVISION, new["metadata"]["annotations"])
        oidc.check_mount(new)

    def test_reject_unknown_flags_and_mount(self):
        for args in (LEGACY + ["--oidc-ca-file=/example"], LEGACY + [oidc.FLAG], [oidc.FLAG, oidc.FLAG]):
            with self.assertRaises(oidc.Stop):
                oidc.validate_flags(args, ISSUER, ID)
        old = pod(LEGACY)
        old["spec"]["containers"][0]["volumeMounts"][0]["readOnly"] = False
        with self.assertRaises(oidc.Stop):
            oidc.check_mount(old)

    def test_kubeadm_semantics_and_idempotence(self):
        args = [{"name": a[2:].split("=", 1)[0], "value": a.split("=", 1)[1]} for a in LEGACY]
        args += [{"name": "audit-log-path", "value": "/example/audit.log"}]
        original = config(args)
        new, state = oidc.staged_kubeadm(original, ISSUER, ID)
        self.assertEqual(state, "legacy")
        doc = yaml.safe_load(new)
        self.assertEqual(doc["apiServer"]["extraArgs"], [args[-1], {"name": "authentication-config", "value": str(oidc.AUTH)}])
        self.assertEqual(doc["apiServer"]["certSANs"], ["example.invalid"])
        self.assertEqual(doc["networking"]["dnsDomain"], "cluster.local")
        self.assertEqual(oidc.staged_kubeadm(new, ISSUER, ID), (new, "structured"))
        with self.assertRaises(oidc.Stop):
            oidc.staged_kubeadm(config(args + [{"name": "oidc-ca-file", "value": "/example"}]), ISSUER, ID)

    def test_rbac_contract_rejects_broad_grant(self):
        items = bindings()
        self.assertTrue(oidc.expected_rbac(items))
        items[0]["subjects"][0]["name"] = "system:authenticated"
        self.assertFalse(oidc.expected_rbac(items))
        self.assertFalse(oidc.expected_rbac([]))

    def test_use_existing_public_cli_audience(self):
        self.assertEqual(oidc.current_cli_id(render(), CLI), CLI_ID)
        with self.assertRaises(oidc.Stop):
            oidc.current_cli_id({"jwt": []}, CLI)

    def test_remote_audit_plan_and_persist_gates(self):
        desired = render()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifests" / "kube-apiserver.yaml"
            auth = root / "pki" / "oidc" / "authentication.json"
            manifest.parent.mkdir()
            auth.parent.mkdir(parents=True)
            flag = "--authentication-config=" + str(auth)
            p = pod([flag])
            manifest.write_text(yaml.safe_dump(p))
            auth.write_text(json.dumps(desired))
            cm = {"metadata": {"resourceVersion": "42"},
                  "data": {"ClusterConfiguration": config([])}}
            def fake_k(*args):
                if args[-1] == "--raw=/readyz":
                    return "ok"
                if args[:4] == ("-n", "headlamp", "get", "secret"):
                    value = ISSUER if "idp-issuer-url" in args[-1] else ID
                    return base64.b64encode(value.encode()).decode()
                if args[:2] == ("get", "clusterrolebindings"):
                    return json.dumps({"items": bindings()})
                if "patch" in args:
                    self.fail("Unexpected persistence")
                return json.dumps(cm)
            real_run = oidc.run
            def fake_run(args, message, data=None):
                if args[0] == "curl":
                    if args[-1].endswith(".well-known/openid-configuration"):
                        return json.dumps({"issuer": args[-1].removesuffix(".well-known/openid-configuration"),
                                           "jwks_uri": "https://idp.example.invalid/jwks/"})
                    return json.dumps({"keys": [{}]})
                if args[0] == "kubeadm":
                    return "ok"
                return real_run(args, message, data)
            before = (manifest.read_bytes(), auth.read_bytes())
            with patch.object(oidc, "MANIFEST", manifest), patch.object(oidc, "AUTH", auth), \
                 patch.object(oidc, "FLAG", flag), patch.object(oidc.os, "geteuid", return_value=0), \
                 patch.object(oidc, "mirror", return_value=p), patch.object(oidc, "k", side_effect=fake_k), \
                 patch.object(oidc, "run", side_effect=fake_run):
                req = {"renderer": RENDERER, "action": "audit"}
                self.assertFalse(oidc.main(req))
                self.assertFalse(oidc.main(dict(req, action="plan")))
                with self.assertRaises(oidc.Stop):
                    oidc.main(dict(req, action="persist", approved=True, recovery_confirmed=True))
                self.assertFalse(oidc.main(dict(req, action="configure", approved=True, recovery_confirmed=True)))
            self.assertEqual(before, (manifest.read_bytes(), auth.read_bytes()))
            # Persist with a resourceVersion check, no runtime mutation.
            patches = []
            def persist_k(*args):
                if "patch" in args:
                    patch_data = json.loads(args[-1])
                    patches.append(patch_data)
                    cm["data"]["ClusterConfiguration"] = patch_data[1]["value"]
                    return ""
                return fake_k(*args)
            real_mkdtemp = tempfile.mkdtemp
            def backup_dir(*args, **kwargs):
                if args:
                    return real_mkdtemp(*args)
                return real_mkdtemp(prefix=kwargs["prefix"], dir=tmp)
            with patch.object(oidc, "MANIFEST", manifest), patch.object(oidc, "AUTH", auth), \
                 patch.object(oidc, "FLAG", flag), patch.object(oidc.os, "geteuid", return_value=0), \
                 patch.object(oidc, "mirror", return_value=p), patch.object(oidc, "k", side_effect=persist_k), \
                 patch.object(oidc, "run", side_effect=fake_run), patch.object(oidc, "ready"), \
                 patch.object(oidc.tempfile, "mkdtemp", side_effect=backup_dir):
                request = dict(req, action="persist", approved=True, recovery_confirmed=True, logins_confirmed=True)
                self.assertTrue(oidc.main(request))
                self.assertFalse(oidc.main(request))
            self.assertEqual(len(patches), 1)
            self.assertEqual(patches[0][0], {"op": "test", "path": "/metadata/resourceVersion", "value": "42"})
            self.assertEqual(before, (manifest.read_bytes(), auth.read_bytes()))

            # Simulate known-legacy runtime migration failing its readiness gate:
            # original manifest restored, newly introduced JSON removed, no CM patch.
            legacy = pod(LEGACY)
            manifest.write_text(yaml.safe_dump(legacy))
            auth.unlink()
            legacy_bytes = manifest.read_bytes()
            # kubeadm may already be structured; configure never modifies it.
            with patch.object(oidc, "MANIFEST", manifest), patch.object(oidc, "AUTH", auth), \
                 patch.object(oidc, "FLAG", flag), patch.object(oidc.os, "geteuid", return_value=0), \
                 patch.object(oidc, "mirror", return_value=legacy), patch.object(oidc, "k", side_effect=fake_k), \
                 patch.object(oidc, "run", side_effect=lambda a, m, data=None: "ok" if a[0] == "kubectl" else fake_run(a,m,data)), \
                 patch.object(oidc, "ready", side_effect=[None, oidc.Stop("synthetic failure"), None]), \
                 patch.object(oidc.tempfile, "mkdtemp", side_effect=backup_dir):
                request = dict(req, action="configure", cli_client_id=CLI_ID, approved=True,
                               recovery_confirmed=True, runtime_tested=True)
                with self.assertRaisesRegex(oidc.Stop, "previous authentication restored"):
                    oidc.main(request)
            self.assertEqual(manifest.read_bytes(), legacy_bytes)
            self.assertFalse(auth.exists())



if __name__ == "__main__":
    unittest.main()
