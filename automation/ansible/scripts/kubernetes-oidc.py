"""Supervised kubeadm OIDC inspection/reconciliation; stdin is private JSON."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import yaml

MANIFEST = Path("/etc/kubernetes/manifests/kube-apiserver.yaml")
AUTH = Path("/etc/kubernetes/pki/oidc/authentication.json")
FLAG = "--authentication-config=" + str(AUTH)
REVISION = "homelab.local/oidc-config-revision"
KUBECTL = ["kubectl", "--kubeconfig=/etc/kubernetes/admin.conf", "--request-timeout=5s"]


class Stop(Exception):
    """Only fixed, non-sensitive diagnostic messages may be reported."""


def need(condition, message):
    if not condition:
        raise Stop(message)


def run(args, message, data=None):
    try:
        p = subprocess.run(args, input=data, text=True, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise Stop(message) from None
    need(p.returncode == 0, message)
    return p.stdout


def k(*args):
    return run(KUBECTL + list(args), "Kubernetes request failed (inspect privately)")


def container(pod):
    containers = [c for c in pod["spec"]["containers"] if c["name"] == "kube-apiserver"]
    need(len(containers) == 1, "Expected exactly one API server container")
    return containers[0]


def check_mount(pod):
    volumes = {v["name"]: v for v in pod["spec"]["volumes"]}
    need(any(m["mountPath"] == "/etc/kubernetes/pki"
             and m.get("readOnly") is True
             and volumes.get(m["name"], {}).get("hostPath", {}).get("path") == "/etc/kubernetes/pki"
             for m in container(pod)["volumeMounts"]),
         "Expected existing read-only kubeadm PKI hostPath mount")


def oidc_args(command):
    return [arg for arg in command if arg.startswith(("--oidc-", "--authentication-config"))]


def validate_flags(args, issuer, client, allow_empty=False):
    if args == [FLAG]:
        return "structured"
    if not args and allow_empty:
        return "absent"
    expected = {"--oidc-issuer-url=" + issuer, "--oidc-client-id=" + client,
                "--oidc-username-claim=preferred_username", "--oidc-groups-claim=groups"}
    need(len(args) == 4 and set(args) == expected,
         "Unknown or mixed authentication flags; refusing to overwrite")
    return "legacy"


def staged_manifest(pod, desired):
    obj = yaml.safe_load(yaml.safe_dump(pod))
    c = container(obj)
    c["command"] = [arg for arg in c["command"] if arg not in oidc_args(c["command"])] + [FLAG]
    obj["metadata"].setdefault("annotations", {})[REVISION] = hashlib.sha256(
        json.dumps(desired, sort_keys=True).encode()).hexdigest()
    return obj


def staged_kubeadm(config, issuer, client):
    obj = yaml.safe_load(config)
    need(obj.get("apiVersion") == "kubeadm.k8s.io/v1beta4"
         and obj.get("kind") == "ClusterConfiguration",
         "Expected kubeadm v1beta4 ClusterConfiguration")
    api = obj.setdefault("apiServer", {})
    original = api.get("extraArgs", [])
    need(isinstance(original, list) and all(isinstance(a, dict) and
         isinstance(a.get("name"), str) and isinstance(a.get("value"), str) for a in original),
         "Expected kubeadm v1beta4 extraArgs name/value list")
    owned = [a for a in original if a["name"].startswith("oidc-") or
             a["name"] == "authentication-config"]
    state = validate_flags(["--" + a["name"] + "=" + a["value"] for a in owned],
                           issuer, client, allow_empty=True)
    if state == "structured":
        return config, state
    api["extraArgs"] = [a for a in original if a not in owned] + [
        {"name": "authentication-config", "value": str(AUTH)}]
    return yaml.safe_dump(obj, sort_keys=False), state


def expected_rbac(bindings):
    expected = {
        "headlamp-oidc-admin": ("cluster-admin", "Headlamp Admins"),
        "headlamp-oidc-viewer": ("view", "Headlamp Viewers"),
        "kubernetes-cli-oidc-admin": ("cluster-admin", "oidc:kubernetes-cli:Kubernetes CLI Admins"),
        "kubernetes-cli-oidc-viewer": ("view", "oidc:kubernetes-cli:Kubernetes CLI Viewers"),
    }
    by_name = {b["metadata"]["name"]: b for b in bindings}
    for name, (role, group) in expected.items():
        b = by_name.get(name, {})
        if b.get("roleRef") != {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": role}:
            return False
        if b.get("subjects") != [{"apiGroup": "rbac.authorization.k8s.io", "kind": "Group", "name": group}]:
            return False
    return not any(b.get("roleRef", {}).get("name") == "cluster-admin" and
                   any(s.get("kind") == "Group" and s.get("name") == "system:authenticated"
                       for s in b.get("subjects", [])) for b in bindings)


def current_cli_id(auth, issuer):
    matches = [j["issuer"]["audiences"] for j in auth.get("jwt", [])
               if j["issuer"]["url"] == issuer]
    need(len(matches) == 1 and len(matches[0]) == 1,
         "Supply the CLI public client ID explicitly; expected a single existing audience")
    return matches[0][0]


def private_write(path, data, stage_dir=None):
    # Atomic rename on the same filesystem; the static-pod staging file MUST
    # be outside the watched manifests directory.
    fd, name = tempfile.mkstemp(prefix=".oidc-", dir=stage_dir or path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def mirror():
    pods = json.loads(k("-n", "kube-system", "get", "pods",
                        "-l", "component=kube-apiserver", "-o", "json"))["items"]
    need(len(pods) == 1, "Expected a single control-plane API server")
    return pods[0]


def ready(expected, old_uid=None):
    for _ in range(36):
        try:
            need(k("get", "--raw=/readyz").strip() == "ok", "API not ready")
            m = mirror()
            need(old_uid is None or m["metadata"]["uid"] != old_uid, "Old API server pod")
            need(container(m)["command"] == container(expected)["command"], "Unexpected live arguments")
            revision = expected["metadata"].get("annotations", {}).get(REVISION)
            need(m["metadata"].get("annotations", {}).get(REVISION) == revision, "Old API configuration")
            need(any(c["type"] == "Ready" and c["status"] == "True"
                     for c in m.get("status", {}).get("conditions", [])), "API pod not ready")
            nodes = json.loads(k("get", "nodes", "-o", "json"))["items"]
            need(nodes and all(any(c["type"] == "Ready" and c["status"] == "True"
                                   for c in n["status"]["conditions"]) for n in nodes), "Node not ready")
            return
        except (Stop, KeyError, ValueError):
            time.sleep(5)
    raise Stop("API readiness or mirror verification timed out")


def main(request):
    action = request["action"]
    need(action in ("audit", "plan", "configure", "persist"), "Unsupported action")
    need(os.geteuid() == 0, "Root required")
    need(MANIFEST.is_file() and not MANIFEST.is_symlink() and
         not AUTH.is_symlink() and not AUTH.parent.is_symlink(), "Unexpected authentication file layout")
    raw_manifest = MANIFEST.read_bytes()
    pod = yaml.safe_load(raw_manifest)
    check_mount(pod)
    live = mirror()
    check_mount(live)
    need(container(pod)["command"] == container(live)["command"], "Static and live API commands differ")
    need(k("get", "--raw=/readyz").strip() == "ok", "API is not ready")
    cm = json.loads(k("-n", "kube-system", "get", "cm", "kubeadm-config", "-o", "json"))
    original_cm = cm["data"]["ClusterConfiguration"]

    def secret(key):
        return base64.b64decode(k("-n", "headlamp", "get", "secret", "headlamp-oidc",
                                 "-o", "jsonpath={.data." + key + "}").strip(), validate=True).decode()

    head_issuer, head_id = secret("idp-issuer-url"), secret("client-id")
    need(head_issuer.endswith("/headlamp/"), "Unexpected Headlamp issuer")
    cli_issuer = head_issuer[:-len("headlamp/")] + "kubernetes-cli/"
    state = validate_flags(oidc_args(container(pod)["command"]), head_issuer, head_id)
    raw_auth = AUTH.read_bytes() if AUTH.exists() else None
    need(state != "structured" or raw_auth is not None, "Structured configuration file missing")
    old_auth = json.loads(raw_auth) if raw_auth is not None else {}
    cli_id = request.get("cli_client_id") or current_cli_id(old_auth, cli_issuer)
    desired = json.loads(run(["jq", "-n", "--arg", "headlamp_issuer", head_issuer,
                             "--arg", "headlamp_client_id", head_id,
                             "--arg", "cli_issuer", cli_issuer, "--arg", "cli_client_id", cli_id,
                             request["renderer"]], "Authentication renderer rejected inputs"))
    next_cm, cm_state = staged_kubeadm(original_cm, head_issuer, head_id)
    runtime_matches = state == "structured" and old_auth == desired
    rbac_matches = expected_rbac(json.loads(k("get", "clusterrolebindings", "-o", "json"))["items"])
    if state == "structured":
        need(old_auth.get("kind") == "AuthenticationConfiguration" and
             len(old_auth.get("jwt", [])) == 2, "Unrecognized existing structured configuration")
    print(json.dumps({"runtime": state, "renderer_matches": runtime_matches,
                      "kubeadm": cm_state, "kubeadm_matches": next_cm == original_cm,
                      "expected_rbac_bindings_match": rbac_matches,
                      "mutation": action if action in ("configure", "persist") else "none"}), flush=True)
    if action == "audit":
        return False

    for issuer in (head_issuer, cli_issuer):
        discovery = json.loads(run(["curl", "-fsS", "--connect-timeout", "5", "--max-time", "15",
                                    issuer + ".well-known/openid-configuration"], "Issuer discovery failed"))
        need(discovery.get("issuer") == issuer and discovery.get("jwks_uri", "").startswith("https://"),
             "Issuer discovery mismatch")
        keys = json.loads(run(["curl", "-fsS", "--connect-timeout", "5", "--max-time", "15",
                               discovery["jwks_uri"]], "JWKS lookup failed"))
        need(bool(keys.get("keys")), "Empty signing keys")
    with tempfile.TemporaryDirectory(prefix="oidc-kubeadm-") as tmp:
        path = Path(tmp) / "ClusterConfiguration.yaml"
        path.write_text(next_cm)
        run(["kubeadm", "config", "validate", "--config", str(path)], "Kubeadm candidate invalid")

    if action == "plan":
        return False

    need(rbac_matches, "Expected OIDC RBAC bindings differ; review Flux and RBAC first")
    # Both mutations have separately reviewed preconditions in the Ansible play.
    need(request.get("approved") is True and request.get("recovery_confirmed") is True,
         "Explicit apply and independent recovery approval required")
    if action == "persist":
        need(runtime_matches and request.get("logins_confirmed") is True,
             "Persist only a matching runtime after fresh Headlamp and CLI login tests")
        ready(pod)
        if next_cm == original_cm:
            return False
    elif runtime_matches:
        return False
    else:
        need(request.get("runtime_tested") is True,
             "Independent runtime validation and change-window approval required")
        # Never silently replace an unknown issuer/mapping set: only manage the
        # reviewed schema and these two issuer URLs. Other authenticators require
        # an explicit design change before reconciliation.
        if state == "structured":
            need(set(old_auth) == set(desired) and
                 {j["issuer"]["url"] for j in old_auth["jwt"]} == {head_issuer, cli_issuer},
                 "Existing authenticator set differs; manual review required")
        ready(pod)
        candidate = staged_manifest(pod, desired)
        candidate_bytes = yaml.safe_dump(candidate, sort_keys=False).encode()
        run(KUBECTL + ["create", "--dry-run=client", "-f", "-", "-o", "name"],
            "Static Pod candidate invalid", candidate_bytes.decode())

    backup = Path(tempfile.mkdtemp(prefix="kubernetes-oidc-ansible-", dir="/root"))
    private_write(backup / "kube-apiserver.yaml", raw_manifest)
    private_write(backup / "kubeadm-config.json", json.dumps(cm).encode())
    if raw_auth is not None:
        private_write(backup / "authentication.json", raw_auth)
    print("Private recovery backup created: " + str(backup), flush=True)
    need(MANIFEST.read_bytes() == raw_manifest and
         (AUTH.read_bytes() if AUTH.exists() else None) == raw_auth,
         "Concurrent host-side authentication change detected")
    if action == "persist":
        # JSON patch resourceVersion test prevents overwriting concurrent kubeadm changes.
        patch = [{"op": "test", "path": "/metadata/resourceVersion", "value": cm["metadata"]["resourceVersion"]},
                 {"op": "replace", "path": "/data/ClusterConfiguration", "value": next_cm}]
        k("-n", "kube-system", "patch", "cm", "kubeadm-config", "--type=json", "-p", json.dumps(patch))
        need(json.loads(k("-n", "kube-system", "get", "cm", "kubeadm-config", "-o", "json"))
             ["data"]["ClusterConfiguration"] == next_cm, "Persistence verification failed; inspect privately")
        return True

    # Runtime first, persistence deliberately separate. Restart is forced via
    # a static-pod annotation even for a structured-to-structured update.
    # This avoids mistaking API readiness for a successful file hot reload.
    AUTH.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        private_write(AUTH, (json.dumps(desired, indent=2) + "\n").encode())
        private_write(MANIFEST, candidate_bytes, MANIFEST.parent.parent)
        ready(candidate, old_uid=live["metadata"]["uid"])
    except Exception:
        # Restore both original artifacts; kubeadm was not modified here.
        if raw_auth is not None:
            private_write(AUTH, raw_auth)
        private_write(MANIFEST, raw_manifest, MANIFEST.parent.parent)
        ready(pod)
        if raw_auth is None:
            AUTH.unlink(missing_ok=True)
        raise Stop("Runtime verification failed; previous authentication restored")
    return True


if __name__ == "__main__":
    os.umask(0o077)
    try:
        changed = main(json.load(sys.stdin))
        print("CHANGED" if changed else "UNCHANGED")
    except Stop as exc:
        print("STOP: " + str(exc))
        sys.exit(1)
    except Exception:
        # Never serialize exceptions or subprocess stderr containing private values.
        print("STOP: unexpected input or host error; inspect privately")
        sys.exit(1)
