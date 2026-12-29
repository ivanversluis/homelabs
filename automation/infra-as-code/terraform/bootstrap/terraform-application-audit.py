#!/usr/bin/env python3
"""Read-only, allowlisted report for the application framework migration.

Never print API responses, resource attributes, environment variables, state
addresses, URLs, exception messages or other runtime strings.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from collections import Counter
from urllib.error import HTTPError
from urllib.parse import urlencode, quote, urlsplit
from urllib.request import (Request, build_opener, HTTPRedirectHandler,
                            ProxyHandler)

ROOT = Path(__file__).resolve().parents[4]
DEPLOY = ROOT / "automation/infra-as-code/terraform/deployments"
STATE = Path("/var/lib/terraform-state/homelab/terraform.tfstate")
MAX_BYTES = 16 * 1024 * 1024
CF = "https://api.cloudflare.com/client/v4"
CATEGORIES = {
    "cloudflare_dns_record": "dns",
    "cloudflare_zero_trust_tunnel_cloudflared_config": "tunnel",
    "cloudflare_zero_trust_access_application": "access-app",
    "cloudflare_zero_trust_access_policy": "access-policy",
    "cloudflare_zero_trust_access_service_token": "access-token",
    "authentik_provider_oauth2": "oidc",
    "authentik_application": "application",
    "authentik_group": "group",
    "authentik_application_entitlement": "entitlement",
    "vault_generic_secret": "vault-secret",
    "vault_policy": "vault-policy",
}


# Provider v2026.8.0 stores application IDs as slugs and entitlement IDs
# as policy-binding-model UUIDs. Do not compare unlike identifiers.
AK_KEYS = {
    "providers/oauth2/": "pk",
    "core/applications/": "slug",
    "core/groups/": "pk",
    "core/application_entitlements/": "pbm_uuid",
}

SAFE_STATUSES = frozenset("""response-too-large invalid-response unauthorized forbidden not-found rate-limited http-error request-failed missing-input invalid-endpoint https-required unsupported-inventory state-locked state-unstable unsupported-state api-error unstable-pagination incomplete-pagination pagination-unverified pagination-limit empty-ingress metadata-incomplete""".split())


class Unavailable(Exception):
    """A fixed, safe status only."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get_json(url, headers):
    # No redirects or environment proxy forwarding of authorization headers.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(Request(url, headers=headers, method="GET"),
                         timeout=15) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise Unavailable("response-too-large")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise Unavailable("invalid-response")
        return result
    except HTTPError as exc:
        # Never read or print HTTP error bodies, headers, or URL.
        raise Unavailable({401: "unauthorized", 403: "forbidden",
                           404: "not-found", 429: "rate-limited"}.get(
                               exc.code, "http-error")) from None
    except (OSError, ValueError):
        raise Unavailable("request-failed") from None


def env(name, fallback=None):
    value = os.environ.get(name) or (os.environ.get(fallback) if fallback else None)
    if not value:
        raise Unavailable("missing-input")
    return value


def endpoint(value, allow_internal_http=False):
    p = urlsplit(value)
    if p.username or p.password or p.query or p.fragment or not p.hostname:
        raise Unavailable("invalid-endpoint")
    if p.scheme != "https" and not (
        allow_internal_http and value.rstrip("/") ==
        "http://vault.vault.svc.cluster.local:8200"
    ):
        raise Unavailable("https-required")
    return value.rstrip("/")


def declared(deploy=DEPLOY):
    text = (deploy / "tunnel.tf").read_text()
    block = re.search(r"managed_apps\s*=\s*\{(.*?)\n  \}", text, re.S)
    dns = re.search(r"dns_missing_apps\s*=\s*toset\(\[(.*?)\]\)", text, re.S)
    if not block or not dns:
        raise Unavailable("unsupported-inventory")
    rows = re.findall(r'^\s*"([a-z0-9-]+)\.\$\{var\.domain\}"\s*=\s*\{([^}\n]+)\}', block[1], re.M)
    declarations = re.findall(r'^\s*"[^"\n]+"\s*=', block[1], re.M)
    apps = {}
    for host, attrs in rows:
        svc = re.search(r'\bservice\s*=\s*"([^"]+)"', attrs)
        if not svc or host in apps:
            raise Unavailable("unsupported-inventory")
        apps[host] = (svc[1], bool(re.search(r'no_tls_verify\s*=\s*true', attrs)))
    managed = set(re.findall(r'"([a-z0-9-]+)"', dns[1]))
    if (deploy / "gatus/main.tf").is_file() and "cloudflare_dns_record" in (deploy / "gatus/main.tf").read_text():
        managed.add("gatus")
    if not apps or len(rows) != len(declarations) or not managed <= apps.keys():
        raise Unavailable("unsupported-inventory")
    return apps, managed


def snapshot(path):
    if path.with_name("." + path.name + ".lock.info").exists():
        raise Unavailable("state-locked")
    before = path.stat()
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    after = path.stat()
    signature = lambda s: (s.st_ino, s.st_size, s.st_mtime_ns)
    if len(raw) > MAX_BYTES or signature(before) != signature(after):
        raise Unavailable("state-unstable")
    if path.with_name("." + path.name + ".lock.info").exists():
        raise Unavailable("state-locked")
    state = json.loads(raw)
    if not isinstance(state, dict) or state.get("version") != 4 or not isinstance(state.get("resources"), list):
        raise Unavailable("unsupported-state")
    return state, hashlib.sha256(raw).digest()


def resources(state):
    result = {}
    for r in state["resources"]:
        if r.get("mode") != "managed":
            continue
        kind = r.get("type")
        if not isinstance(kind, str) or not isinstance(r.get("instances"), list):
            raise Unavailable("unsupported-state")
        for instance in r["instances"]:
            attrs = instance.get("attributes")
            if not isinstance(attrs, dict):
                raise Unavailable("unsupported-state")
            result.setdefault(kind, []).append(attrs)
    return result


def cf_get(path, token, **query):
    result = get_json(CF + path + ("?" + urlencode(query) if query else ""),
                      {"Authorization": "Bearer " + token})
    if result.get("success") is not True:
        raise Unavailable("api-error")
    return result


def cf_list(path, token):
    rows = []
    seen = set()
    for page in range(1, 101):
        response = cf_get(path, token, page=page, per_page=100)
        batch = response.get("result")
        if not isinstance(batch, list) or not all(isinstance(r, dict) for r in batch):
            raise Unavailable("invalid-response")
        for item in batch:
            key = item.get("id")
            if not isinstance(key, str) or key in seen:
                raise Unavailable("unstable-pagination")
            seen.add(key)
        rows.extend(batch)
        info = response.get("result_info") or {}
        total = info.get("total_count")
        pages = info.get("total_pages")
        if isinstance(total, int) and len(rows) > total:
            raise Unavailable("unstable-pagination")
        if isinstance(total, int) and len(rows) == total:
            return rows
        if isinstance(pages, int) and page >= pages:
            if isinstance(total, int) and len(rows) != total:
                raise Unavailable("incomplete-pagination")
            return rows
        if not isinstance(total, int) and not isinstance(pages, int):
            # Some Access endpoints expose page/per_page/count but no total.
            per_page, count = info.get("per_page"), info.get("count")
            if (info.get("page") == page and isinstance(per_page, int)
                    and per_page > 0 and count == len(batch)):
                if len(batch) < per_page:
                    return rows
                continue
        if not isinstance(total, int) and not isinstance(pages, int) and len(batch) < 100:
            # No authoritative total: do not claim a complete inventory.
            if not batch and page == 1:
                return []
            raise Unavailable("pagination-unverified")
        if not batch:
            raise Unavailable("incomplete-pagination")
    raise Unavailable("pagination-limit")


def authentik_list(base, path, token):
    field = AK_KEYS[path]
    rows = []
    seen = set()
    for page in range(1, 101):
        response = get_json(base + "/api/v3/" + path + "?" +
                            urlencode({"page": page, "page_size": 100}),
                            {"Authorization": "Bearer " + token})
        batch = response.get("results")
        pagination = response.get("pagination")
        if not isinstance(batch, list) or not isinstance(pagination, dict):
            raise Unavailable("invalid-response")
        for item in batch:
            key = identity(item, field)
            if key is None:
                raise Unavailable("invalid-response")
            # These relationship fields are required for per-app attribution.
            if path == "core/applications/" and (
                    identity(item, "pk") is None or "provider" not in item
                    or (item["provider"] is not None and identity(item, "provider") is None)):
                raise Unavailable("invalid-response")
            if path == "core/application_entitlements/" and identity(item, "app") is None:
                raise Unavailable("invalid-response")
            if key in seen:
                raise Unavailable("unstable-pagination")
            seen.add(key)
        rows.extend(batch)
        total = pagination.get("count")
        pages = pagination.get("total_pages")
        if not isinstance(total, int) or not isinstance(pages, int):
            raise Unavailable("pagination-unverified")
        if page >= pages:
            if len(rows) != total:
                raise Unavailable("incomplete-pagination")
            return rows
        if not batch:
            raise Unavailable("incomplete-pagination")
    raise Unavailable("pagination-limit")


def identity(row, field):
    value = row.get(field) if isinstance(row, dict) else None
    if type(value) in (str, int) and str(value):
        return str(value)
    return None


def ids(rows, field="id"):
    return {key for row in rows if (key := identity(row, field)) is not None}


def module_resources(state, known_modules):
    result = {}
    for resource in state["resources"]:
        match = re.match(r"^module\.([a-z0-9-]+)(?:\.|$)", resource.get("module", ""))
        kind = resource.get("type")
        if (resource.get("mode") == "managed" and match
                and match[1] in known_modules and kind in CATEGORIES):
            result.setdefault(match[1], {}).setdefault(kind, []).extend(
                instance["attributes"] for instance in resource["instances"])
    return result


def oidc_declarations(deploy=DEPLOY):
    """Map published alias to (module, Authentik slug), from tracked HCL only."""
    result = {}
    for file in sorted(deploy.glob("*/main.tf")):
        text = file.read_text()
        slug = re.search(r'\bapp_slug\s*=\s*"([a-z0-9-]+)"', text)
        subdomain = re.search(r'\bsubdomain\s*=\s*"([a-z0-9-]+)"', text)
        if not slug:
            continue
        # Native Kubernetes CLI OIDC is deliberately not a published alias.
        # Keep unknown non-published declarations fail-closed.
        if not subdomain and file.parent.name == "kubernetes-cli" and slug[1] == "kubernetes-cli":
            continue
        if not subdomain and file.parent.name != "gatus":
            raise Unavailable("unsupported-inventory")
        alias = subdomain[1] if subdomain else "gatus"
        if alias in result:
            raise Unavailable("unsupported-inventory")
        result[alias] = (file.parent.name, slug[1])
    return result


def ownership_counts(owned, live, field="id", all_live=None, all_owned=None):
    """Only numeric counts. None means unavailable, not an empty inventory.

    For relationship-scoped inventories show matches in scope, plus missing
    state IDs in the full inventory when available (distinct from wrong scope).
    """
    state_ids = ids(owned) if owned is not None else set()
    live_ids = ids(live, field) if live is not None else set()
    fields = [
        "state=" + (str(len(owned)) if owned is not None else "not-checked"),
        "live=" + (str(len(live)) if live is not None else "not-checked"),
    ]
    if owned is not None and live is not None:
        fields.extend(("matched=" + str(len(state_ids & live_ids)),
                       "outside-state-scope=" + str(len(live_ids - state_ids))))
        if all_owned is not None:
            global_ids = ids(all_owned)
            fields.extend(("external=" + str(len(live_ids - global_ids)),
                           "other-module=" + str(len((live_ids & global_ids) - state_ids))))
        if all_live is not None:
            all_ids = ids(all_live, field)
            fields.extend(("missing=" + str(len(state_ids - all_ids)),
                           "other-scope=" + str(len((state_ids & all_ids) - live_ids))))
    return ",".join(fields)


def access_host_matches(row, host):
    """Exact public hostname (including path-specific apps); not policy coverage."""
    destinations = row.get("destinations")
    if destinations:
        values = [d.get("uri") for d in destinations
                  if isinstance(d, dict) and d.get("type") == "public"]
    else:
        values = list(row.get("self_hosted_domains") or [])
        values.append(row.get("domain"))
    for value in values:
        if not isinstance(value, str):
            continue
        # Cloudflare domain/URI may include a path or a scheme.
        parsed = urlsplit(value if "://" in value else "//" + value)
        if parsed.hostname and parsed.hostname.lower().rstrip(".") == host:
            return True
    return False


def application_ownership(alias, host, declaration, scoped_state, state,
                          ak_live, access_live, path, metadata, policy, vault_inventory=True):
    """Build a redacted report for one repository-declared published alias."""
    app_kind = "authentik_application"
    oidc_kind = "authentik_provider_oauth2"
    group_kind = "authentik_group"
    ent_kind = "authentik_application_entitlement"
    access_kind = "cloudflare_zero_trust_access_application"
    if declaration:
        module, slug = declaration
        rows = scoped_state.get(module, {}) if scoped_state is not None else None
        def owned(kind):
            return rows.get(kind, []) if rows is not None else None
        def globally_owned(kind):
            return state.get(kind, []) if state is not None else None
        applications = ak_live.get(app_kind)
        app_live = ([r for r in applications if identity(r, "slug") == slug]
                    if applications is not None else None)
        providers = ak_live.get(oidc_kind)
        entitlements = ak_live.get(ent_kind)
        # Follow actual app relationships, not display-name guesses.
        provider_ids = {v for r in (app_live or []) if (v := identity(r, "provider"))}
        app_pks = ids(app_live or [], "pk")
        provider_live = ([r for r in providers if identity(r, "pk") in provider_ids]
                         if providers is not None and app_live is not None else None)
        entitlement_live = ([r for r in entitlements if identity(r, "app") in app_pks]
                            if entitlements is not None and app_live is not None else None)
        groups = ak_live.get(group_kind)
        group_owned = owned(group_kind)
        # Groups are global; only state-declared group IDs can be attributed.
        group_live = ([r for r in groups if identity(r, "pk") in ids(group_owned)]
                      if groups is not None and group_owned is not None else None)
        auth = ("authentik-app[" + ownership_counts(owned(app_kind), app_live, "slug", applications, globally_owned(app_kind))
                + "] oidc[" + ownership_counts(owned(oidc_kind), provider_live, "pk", providers, globally_owned(oidc_kind))
                + "] entitlements[" + ownership_counts(owned(ent_kind), entitlement_live, "pbm_uuid", entitlements, globally_owned(ent_kind))
                + "] groups-state-scope[" + ownership_counts(group_owned, group_live, "pk", groups) + "]")
        # A slug can survive recreation; flag UUID drift when both sides expose one.
        if len(app_live or []) == 1 and len(owned(app_kind) or []) == 1:
            state_uuid = identity(owned(app_kind)[0], "uuid")
            live_uuid = identity(app_live[0], "pk")
            if state_uuid and live_uuid and state_uuid != live_uuid:
                auth += " application-uuid=changed"
    else:
        auth = "oidc=not-declared"
    # Access is manual by design; check exact known hostname, plus module-owned
    # state IDs so a stale hostname is not mistaken for external ownership.
    access = ([r for r in access_live if access_host_matches(r, host)]
              if access_live is not None and host is not None else None)
    if state is None:
        access_owned = None
    else:
        module_owned = (scoped_state or {}).get(declaration[0], {}).get(access_kind, []) if declaration else []
        module_ids = ids(module_owned)
        host_owned = [r for r in state.get(access_kind, [])
                      if identity(r, "id") in module_ids or
                      (host is not None and access_host_matches(r, host))]
        access_owned = host_owned
    access_report = ownership_counts(access_owned, access, "id", access_live,
                                     state.get(access_kind, []) if state is not None else None)
    if path:
        secret = "not-checked" if state is None else (
            "state-owned" if any(r.get("path") == "secret/" + path
                                 for r in state.get("vault_generic_secret", []))
            else "not-in-state")
        expected_policy = "eso-read-" + path.replace("/", "-")
        policy_state = "manual-review" if not declaration else ("not-checked" if state is None else (
            "state-owned" if any(r.get("name") == expected_policy for r in state.get("vault_policy", []))
            else "not-in-state"))
        vault = ("vault-secret=" + secret + ",metadata=" + metadata
                 + " eso-policy=" + policy_state + ",live=" + policy)
    else:
        vault = "vault=not-declared" if vault_inventory else "vault=not-checked"
    return "Ownership " + alias + ": " + auth + " access-exact-host[" + access_report + "] " + vault


def dns_status(host, wanted, records, state_records, target, zone):
    matches = [r for r in records if (r.get("name") or "").lower().rstrip(".") == host]
    owned = [r for r in state_records if r.get("zone_id") == zone and
             (str(r.get("name", "")).lower().rstrip(".") in (host, host.split(".")[0]))]
    if not matches:
        return "missing-state-owned" if owned else "missing"
    if len(matches) != 1:
        return "conflicting"
    record = matches[0]
    if (record.get("type") != "CNAME" or record.get("proxied") is not True or
        (record.get("content") or "").lower().rstrip(".") != target):
        return "conflicting"
    if record.get("id") in ids(owned):
        return "state-owned" if wanted else "state-owned-unexpected"
    if owned:
        return "state-conflict"
    return "import-candidate" if wanted else "external-matching"


def route_status(host, expected, rules):
    matching = [r for r in rules if (r.get("hostname") or "").lower().rstrip(".") == host]
    if not matching:
        return "missing"
    if len(matching) > 1:
        return "duplicate"
    rule = matching[0]
    origin = rule.get("originRequest") or rule.get("origin_request") or {}
    if not isinstance(origin, dict):
        return "origin-settings-review"
    if rule.get("path"):
        return "path-review"
    if (rule.get("service") != expected[0] or
        bool(origin.get("noTLSVerify", origin.get("no_tls_verify", False))) != expected[1]):
        return "origin-mismatch"
    return "matching"


def vault_paths(root=ROOT):
    deploy = root / "automation/infra-as-code/terraform/deployments"
    paths = {}
    for file in sorted(deploy.glob("*/main.tf")):
        text = file.read_text()
        slug = re.search(r'\bapp_slug\s*=\s*"([a-z0-9-]+)"', text)
        prefix = re.search(r'\bvault_path_prefix\s*=\s*"(infra|apps)"', text)
        if slug and prefix:
            paths[slug[1]] = prefix[1] + "/" + slug[1]
    if (deploy / "gatus/main.tf").is_file():
        paths["gatus"] = "infra/gatus"
    # This path and key are declared by the existing Pi-hole ExternalSecret.
    pihole = root / "services/dns/pihole/k8s/pihole-externalsecret.yaml"
    if pihole.is_file() and "key: services/dns/pihole" in pihole.read_text():
        paths["pihole"] = "services/dns/pihole"
    return paths


def run():
    incomplete = False

    def section(label, func):
        nonlocal incomplete
        try:
            return func()
        except Unavailable as exc:
            # Only statuses created by this program may reach this branch.
            incomplete = True
            print(label + ": " + (str(exc) if str(exc) in SAFE_STATUSES else "unavailable"))
        except Exception:
            incomplete = True
            print(label + ": unavailable")
        return None

    print("Application framework migration audit (read-only)")
    inventory = section("Repository inventory", declared)
    state_result = section("Terraform state", lambda: snapshot(STATE))
    state = section("Terraform resource inventory",
                    lambda: resources(state_result[0])) if state_result else None
    scoped_state = section("Module ownership inventory", lambda: module_resources(
        state_result[0], {p.parent.name for p in DEPLOY.glob("*/main.tf")})) if state is not None else None
    if state is not None:
        counts = Counter()
        for alias, app_resources in sorted((scoped_state or {}).items()):
            app_count = {CATEGORIES[kind]: len(rows) for kind, rows in app_resources.items()}
            print("State module " + alias + ": " + ", ".join(
                kind + "=" + str(count) for kind, count in sorted(app_count.items())))
        for kind, instances in state.items():
            counts[CATEGORIES.get(kind, "other")] += len(instances)
        for label in sorted(set(CATEGORIES.values()) | {"other"}):
            print("State " + label + ": " + str(counts[label]))
    if inventory:
        apps, managed = inventory
        print("Declared routes: " + str(len(apps)))
        print("Declared managed DNS: " + str(len(managed)))

    def cf_inputs():
        return (env("AUDIT_CLOUDFLARE_TOKEN", "TF_VAR_cloudflare_api_token"),
                quote(env("TF_VAR_cloudflare_account_id"), safe=""),
                quote(env("TF_VAR_cloudflare_zone_id"), safe=""),
                quote(env("TF_VAR_cloudflare_tunnel_id"), safe=""),
                env("TF_VAR_domain").lower().rstrip("."))

    access_live = None
    domain = None
    cf = section("Cloudflare inputs", cf_inputs)
    if cf:
        token, account, zone, tunnel, domain = cf
        prefix = "/accounts/" + account
        records = section("Cloudflare DNS", lambda: cf_list("/zones/" + zone + "/dns_records", token))
        if records is not None:
            print("Cloudflare DNS records: " + str(len(records)))
        def read_routes():
            result = cf_get(prefix + "/cfd_tunnel/" + tunnel + "/configurations", token)
            rules = result["result"]["config"]["ingress"]
            if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
                raise Unavailable("invalid-response")
            if not rules:
                raise Unavailable("empty-ingress")
            return rules
        rules = section("Cloudflare tunnel", read_routes)
        if rules is not None:
            print("Tunnel rules including fallback: " + str(len(rules)))
            catchalls = [i for i, rule in enumerate(rules)
                         if not rule.get("hostname") and not rule.get("path")]
            print("Terminal fallback: " + ("valid" if catchalls == [len(rules)-1]
                  and rules[-1].get("service") == "http_status:404" else "review"))
            print("Wildcard/path rules: " + str(sum(bool(r.get("path") or
                  "*" in (r.get("hostname") or "")) for r in rules)))
        if inventory:
            def compare():
                for alias, expected in sorted(apps.items()):
                    host = alias + "." + domain
                    rs = route_status(host, expected, rules) if rules is not None else "not-checked"
                    ds = dns_status(host, alias in managed, records,
                                    state.get("cloudflare_dns_record", []),
                                    tunnel.lower() + ".cfargotunnel.com", zone) if records is not None and state is not None else "not-checked"
                    # Alias comes exclusively from the tracked HCL parser.
                    print("Application " + alias + ": route=" + rs + ", dns=" + ds)
                if rules is not None:
                    declared_hosts = {a + "." + domain for a in apps}
                    print("Other hostname rules: " + str(sum(bool(r.get("hostname"))
                          and r["hostname"].lower().rstrip(".") not in declared_hosts for r in rules)))
            section("Cloudflare comparison", compare)
        for label, suffix, kind in [
            ("Access applications", "/access/apps", "cloudflare_zero_trust_access_application"),
            ("Access reusable policies", "/access/policies", "cloudflare_zero_trust_access_policy"),
            ("Access service tokens", "/access/service_tokens", "cloudflare_zero_trust_access_service_token"),
        ]:
            live = section(label, lambda: cf_list(prefix + suffix, token))
            if kind == "cloudflare_zero_trust_access_application":
                access_live = live
            if live is not None:
                print(label + ": " + str(len(live)))
                if state is not None:
                    print(label + " matched to state: " + str(len(ids(live) & ids(state.get(kind, [])))))

    ak_live = {}
    ak = section("Authentik inputs", lambda: (
        endpoint(env("TF_VAR_authentik_url")), env("AUDIT_AUTHENTIK_TOKEN", "TF_VAR_authentik_token")))
    if ak:
        base, token = ak
        for label, path, kind in [
            ("OIDC providers", "providers/oauth2/", "authentik_provider_oauth2"),
            ("Applications", "core/applications/", "authentik_application"),
            ("Groups", "core/groups/", "authentik_group"),
            ("Entitlements", "core/application_entitlements/", "authentik_application_entitlement"),
        ]:
            live = section("Authentik " + label, lambda: authentik_list(base, path, token))
            ak_live[kind] = live
            if live is not None:
                print("Authentik " + label + ": " + str(len(live)))
                if state is not None:
                    live_ids = ids(live, AK_KEYS[path])
                    print("Authentik " + label + " matched to state: " +
                          str(len(live_ids & ids(state.get(kind, [])))))

    paths = section("Vault path inventory", vault_paths)
    metadata_status = {}
    policy_status = {}
    if paths is not None:
        print("Declared Vault paths: " + str(len(paths)))
        if state is not None:
            owned = {r.get("path") for r in state.get("vault_generic_secret", [])}
            print("Declared Vault paths in state: " + str(sum(
                "secret/" + path in owned for path in paths.values())))
        if not os.environ.get("AUDIT_VAULT_TOKEN"):
            print("Vault live metadata and ESO policies: not-checked (optional token absent)")
            incomplete = True
        else:
            va = section("Vault inputs", lambda: endpoint(env("TF_VAR_vault_address"),
                         os.environ.get("AUDIT_ALLOW_INTERNAL_HTTP") == "1"))
            if va:
                headers = {"X-Vault-Token": env("AUDIT_VAULT_TOKEN")}
                for alias, path in sorted(paths.items()):
                    def metadata():
                        result = get_json(va + "/v1/secret/metadata/" + quote(path, safe="/"), headers)
                        d = result.get("data")
                        if not isinstance(d, dict) or not isinstance(d.get("current_version"), int):
                            raise Unavailable("invalid-response")
                        # Report existence without reading any KV data.
                        version = d.get("versions", {}).get(str(d["current_version"]))
                        if not isinstance(version, dict):
                            raise Unavailable("metadata-incomplete")
                        return "deleted-or-destroyed" if version.get("destroyed") or version.get("deletion_time") else "present"
                    status = section("Vault " + alias + " metadata", metadata)
                    if status:
                        metadata_status[alias] = status
                        print("Vault " + alias + " metadata: " + status)
                    if alias == "pihole":
                        policy_status[alias] = "manual-review"
                        print("Vault pihole ESO policy: manual-review")
                        continue
                    name = "eso-read-" + path.replace("/", "-")
                    def policy():
                        result = get_json(va + "/v1/sys/policies/acl/" + quote(name, safe=""), headers)
                        if not isinstance(result.get("data"), dict):
                            raise Unavailable("invalid-response")
                        return True
                    if section("Vault " + alias + " ESO policy", policy):
                        policy_status[alias] = "present"
                        print("Vault " + alias + " ESO policy: present")
    declarations = section("OIDC declaration inventory", oidc_declarations)
    if inventory and declarations is not None:
        def report_ownership():
            for alias in sorted(apps):
                declaration = declarations.get(alias)
                slug = declaration[1] if declaration else alias
                path = (paths or {}).get(slug)
                print(application_ownership(alias, alias + "." + domain if domain else None,
                      declaration, scoped_state, state, ak_live, access_live, path,
                      metadata_status.get(slug, "not-checked"),
                      policy_status.get(slug, "not-checked"), paths is not None))
        section("Per-application ownership", report_ownership)
    if state_result:
        end = section("Final state check", lambda: snapshot(STATE))
        if end is None or end[1] != state_result[1]:
            incomplete = True
            print("State consistency: changed or locked; discard audit")
        else:
            print("State consistency: unchanged at start/end")
    print("Audit coverage: " + ("INCOMPLETE" if incomplete else "COMPLETE (findings require review)"))
    print("No changes applied; no raw responses, state or secrets emitted.")
    return 2 if incomplete else 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:
        # Never expose a traceback or an exception containing private data.
        print("Audit stopped: unexpected error; no diagnostic payload emitted.")
        sys.exit(2)
