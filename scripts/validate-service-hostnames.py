#!/usr/bin/env python3
"""Check repository hostname consumers against a non-secret service contract.

No runtime domain, credentials, network access or Kubernetes context required.
This is a deliberately bounded Argo CD pilot; public route coverage remains in
validate-public-routes.py. Checks fail on formatting drift as well as value drift.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = "docs/networking/service-hostnames.json"
ARGO = "infra/argocd/helmrelease.yaml"
TF = "automation/infra-as-code/terraform/deployments/argocd/main.tf"
TUNNEL = "automation/infra-as-code/terraform/deployments/tunnel.tf"
GATUS = "platform/observability/monitoring/gatus/gatus-configmap-config.yaml"
HOME = "workloads/apps/homepage/homepage-configmap.yaml"
PATCH = "scripts/iam-patch-authentik-redirect-uris.sh"
OIDC = "scripts/iam-oidc-callback-validation.sh"
ENDPOINTS = "scripts/zero-trust-test-tunnel-endpoints.sh"


def checks(root):
    data = json.loads((root / CONTRACT).read_text())
    if data.get("schema_version") != 1 or set(data.get("services", {})) != {"argocd"}:
        raise ValueError("unsupported hostname contract schema or service set")
    entry = data["services"]["argocd"]
    if set(entry) != {"subdomain", "issuer_subdomain", "issuer_slug", "callback_path", "probe_path"}:
        raise ValueError("unexpected Argo CD contract fields")
    for key in ("subdomain", "issuer_subdomain", "issuer_slug"):
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", entry[key]):
            raise ValueError("invalid hostname label or issuer slug")
    for key in ("callback_path", "probe_path"):
        if not re.fullmatch(r"/[a-zA-Z0-9_/-]+", entry[key]):
            raise ValueError("invalid contract path")

    host = entry["subdomain"]
    issuer = entry["issuer_subdomain"]
    slug = entry["issuer_slug"]
    callback = entry["callback_path"]
    probe = entry["probe_path"]
    flux_host = host + ".${DOMAIN}"
    tf_host = host + ".${var.domain}"
    shell_host = host + ".${D}"

    # Capture unique, full lines or adjacent named blocks. Match exact scheme,
    # hostname, placeholder syntax and path; never print actual mismatched values.
    def line(value):
        return r"^\s*" + re.escape(value) + r"[ \t]*$"

    def assignment(key, value):
        return r"^\s*" + re.escape(key) + r'\s*=\s*"' + re.escape(value) + r'"[ \t]*$'

    return [
        (ARGO, "global domain", line("domain: " + flux_host)),
        (ARGO, "canonical URL", line('url: "https://' + flux_host + '"')),
        (ARGO, "OIDC issuer", line("issuer: https://" + issuer + ".${DOMAIN}/application/o/" + slug + "/")),
        (TF, "application slug", assignment("app_slug", slug)),
        (TF, "application subdomain", assignment("subdomain", host)),
        (TF, "Terraform domain input", r"^\s*domain\s*=\s*var\.domain[ \t]*$"),
        (TF, "redirect URI", r'^\s*redirect_uris\s*=\s*\["' + re.escape("https://" + tf_host + callback) + r'"\][ \t]*$'),
        (TUNNEL, "public route", r'^\s*"' + re.escape(tf_host) + r'"\s*=\s*\{[^\n]*\}[ \t]*$'),
        (TUNNEL, "issuer route", r'^\s*"' + re.escape(issuer + ".${var.domain}") + r'"\s*=\s*\{[^\n]*\}[ \t]*$'),
        (GATUS, "primary version probe", r'^\s*- name: argocd-version\n[ \t]+group: 20-infra\n[ \t]+url: "' + re.escape("https://" + flux_host + probe) + r'"[ \t]*$'),
        (HOME, "navigation link", r'^\s*- Argo CD:\n[ \t]+href: "' + re.escape("https://" + flux_host) + r'"[ \t]*$'),
        (PATCH, "redirect repair", r'^\s*patch_provider[ \t]+"ArgoCD"[ \t]+"' + re.escape("https://" + shell_host + callback) + r'"[ \t]*$'),
        (OIDC, "callback inventory", line('"argocd|argocd|argocd-server|' + slug + "|" + callback + '|argocd-oidc"')),
        (OIDC, "hostname inventory", line('[argocd]="' + host + '"')),
        (OIDC, "issuer discovery", line('local discovery_url="https://' + issuer + '.${DOMAIN}/application/o/${slug}/.well-known/openid-configuration"')),
        (OIDC, "callback URL construction", line('local url="https://${subdomain}.${DOMAIN}${callback_path}"')),
        (OIDC, "hostname construction", line('local hostname="${subdomain}.${DOMAIN}"')),
        (ENDPOINTS, "tunnel URL construction", line('url="https://${subdomain_path}.${DOMAIN}"')),
        (ENDPOINTS, "tunnel probe inventory", line('"ArgoCD|' + host + '"')),
    ]


def validate(root=ROOT):
    errors = []
    try:
        for path, label, pattern in checks(root):
            text = (root / path).read_text()
            if len(re.findall(pattern, text, re.M)) != 1:
                errors.append(f"{path}: {label} differs from hostname contract or is ambiguous")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # Do not echo data or exception contents from config files.
        errors.append(f"Could not validate hostname contract ({type(exc).__name__})")
    return errors


def main():
    errors = validate()
    for error in errors:
        print("ERROR: " + error)
    if not errors:
        print("PASS: Argo CD hostname, issuer and callback declarations agree")
    return bool(errors)


if __name__ == "__main__":
    sys.exit(main())
