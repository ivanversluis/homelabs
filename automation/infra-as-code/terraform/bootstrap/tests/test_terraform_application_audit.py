"""Offline regression tests; all runtime identifiers and credentials are synthetic."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError

FILE = Path(__file__).resolve().parents[1] / "terraform-application-audit.py"
SPEC = importlib.util.spec_from_file_location("application_audit", FILE)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class AuditTests(unittest.TestCase):
    def test_repository_inventory(self):
        apps, managed = audit.declared()
        self.assertIn("pihole", apps)
        self.assertIn("pihole", managed)
        self.assertIn("gatus", managed)
        self.assertTrue(apps["portainer"][1])
        self.assertIn("pihole", audit.vault_paths())

    def test_route_comparison(self):
        host = "app.example.invalid"
        expected = ("http://service:80", False)
        rule = {"hostname": host, "service": expected[0]}
        fallback = {"hostname": None, "service": "http_status:404"}
        self.assertEqual(audit.route_status(host, expected, [rule, fallback]), "matching")
        self.assertEqual(audit.route_status(host, expected, [rule, rule]), "duplicate")
        self.assertEqual(audit.route_status(host, expected, [fallback]), "missing")
        self.assertEqual(audit.route_status(host, expected, [dict(rule, path="/a")]), "path-review")
        self.assertEqual(audit.route_status(host, expected, [dict(rule, service="bad")]), "origin-mismatch")

    def test_dns_ownership(self):
        host = "app.example.invalid"
        target = "synthetic.cfargotunnel.com"
        live = {"name": host, "type": "CNAME", "content": target, "proxied": True, "id": "id"}
        owned = {"name": "app", "zone_id": "zone", "id": "id"}
        def status(records, state, wanted=True):
            return audit.dns_status(host, wanted, records, state, target, "zone")
        self.assertEqual(status([live], [owned]), "state-owned")
        self.assertEqual(status([live], []), "import-candidate")
        self.assertEqual(status([live], [], False), "external-matching")
        self.assertEqual(status([], [owned]), "missing-state-owned")
        self.assertEqual(status([live, live], []), "conflicting")
        self.assertEqual(status([dict(live, proxied=False)], []), "conflicting")
        self.assertEqual(status([live], [dict(owned, id="other")]), "state-conflict")

    def test_state_snapshot_lock_and_no_write(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "terraform.tfstate"
            raw = b'{"version":4,"resources":[]}'
            path.write_bytes(raw)
            self.assertEqual(audit.snapshot(path)[0]["version"], 4)
            self.assertEqual(path.read_bytes(), raw)
            path.with_name(".terraform.tfstate.lock.info").touch()
            with self.assertRaisesRegex(audit.Unavailable, "state-locked"):
                audit.snapshot(path)

    def test_http_get_no_redirect_and_errors_redacted(self):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.read.return_value = b'{"ok":true}'
        with patch.object(audit, "build_opener", return_value=opener) as factory:
            self.assertEqual(audit.get_json("https://example.invalid", {"Authorization": "Bearer PRIVATE"}), {"ok": True})
            self.assertEqual(opener.open.call_args.args[0].get_method(), "GET")
            self.assertIsInstance(factory.call_args.args[1], audit.NoRedirect)
            self.assertEqual(factory.call_args.args[0].proxies, {})
            opener.open.side_effect = HTTPError("https://example.invalid/PRIVATE", 403, "PRIVATE", {}, None)
            with self.assertRaisesRegex(audit.Unavailable, "^forbidden$"):
                audit.get_json("https://example.invalid", {})
        self.assertIsNone(audit.NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_pagination(self):
        pages = [
            {"result": [{"id": "1"}], "result_info": {"total_count": 2}},
            {"result": [{"id": "2"}], "result_info": {"total_count": 2}},
        ]
        with patch.object(audit, "cf_get", side_effect=pages):
            self.assertEqual(len(audit.cf_list("/test", "PRIVATE")), 2)
        with patch.object(audit, "cf_get", side_effect=[pages[0], pages[0]]):
            with self.assertRaisesRegex(audit.Unavailable, "unstable-pagination"):
                audit.cf_list("/test", "PRIVATE")
        with patch.object(audit, "cf_get", return_value={"result": [{"id": "1"}]}):
            with self.assertRaisesRegex(audit.Unavailable, "pagination-unverified"):
                audit.cf_list("/test", "PRIVATE")
        with patch.object(audit, "get_json", return_value={
            "results": [{"pk": "PRIVATE"}], "pagination": {"count": 1, "total_pages": 1}
        }):
            self.assertEqual(len(audit.authentik_list("https://example.invalid", "core/groups/", "PRIVATE")), 1)

    def test_authentik_endpoint_specific_ids(self):
        def page(rows, total, pages):
            return {"results": rows, "pagination": {"count": total, "total_pages": pages}}
        apps = [{"slug": "example-app", "pk": "synthetic-uuid", "provider": 7}]
        ent = [{"pbm_uuid": "synthetic-ent", "app": "synthetic-uuid"}]
        for path, rows, key, expected in [
            ("core/applications/", apps, "slug", {"example-app"}),
            ("core/application_entitlements/", ent, "pbm_uuid", {"synthetic-ent"}),
        ]:
            with patch.object(audit, "get_json", return_value=page(rows, 1, 1)):
                live = audit.authentik_list("https://example.invalid", path, "PRIVATE")
                self.assertEqual(audit.ids(live, audit.AK_KEYS[path]), expected)
                self.assertEqual(audit.ids(live, key) & audit.ids([{"id": next(iter(expected))}]), expected)
        with patch.object(audit, "get_json", side_effect=[page(ent, 2, 2), page(ent, 2, 2)]):
            with self.assertRaisesRegex(audit.Unavailable, "unstable-pagination"):
                audit.authentik_list("https://example.invalid", "core/application_entitlements/", "PRIVATE")
        with patch.object(audit, "get_json", return_value=page([{"pk": "wrong-field"}], 1, 1)):
            with self.assertRaisesRegex(audit.Unavailable, "invalid-response"):
                audit.authentik_list("https://example.invalid", "core/application_entitlements/", "PRIVATE")
        with patch.object(audit, "get_json", return_value=page([{"slug": "example-app"}], 1, 1)):
            with self.assertRaisesRegex(audit.Unavailable, "invalid-response"):
                audit.authentik_list("https://example.invalid", "core/applications/", "PRIVATE")

    def test_declaration_alias_mapping(self):
        declared = audit.oidc_declarations()
        self.assertEqual(declared["bookmarks"], ("linkding", "linkding"))
        self.assertEqual(declared["storage"], ("longhorn", "longhorn"))
        self.assertEqual(declared["stargate"], ("vaultwarden", "vaultwarden"))
        self.assertEqual(declared["gatus"], ("gatus", "gatus"))
        self.assertNotIn("pihole", declared)
        self.assertNotIn("kubernetes-cli", declared)  # native OIDC, no public alias

    def test_unrecognized_unpublished_declaration_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            child = Path(directory) / "unexpected-native"
            child.mkdir()
            (child / "main.tf").write_text('app_slug = "unexpected-native"\n')
            with self.assertRaisesRegex(audit.Unavailable, "unsupported-inventory"):
                audit.oidc_declarations(Path(directory))

    def test_scoped_relationships_and_redaction(self):
        app, provider, group, ent, access = (
            "authentik_application", "authentik_provider_oauth2", "authentik_group",
            "authentik_application_entitlement", "cloudflare_zero_trust_access_application")
        owned = {
            app: [{"id": "PRIVATE-SLUG", "uuid": "PRIVATE-OLD"}],
            provider: [{"id": "1"}, {"id": "2"}],
            group: [{"id": "PRIVATE-GROUP"}, {"id": "PRIVATE-GONE"}],
            ent: [{"id": "PRIVATE-ENT"}, {"id": "PRIVATE-OTHER"}],
            access: [{"id": "PRIVATE-ACCESS", "domain": "old.example.invalid"}],
            "vault_generic_secret": [{"path": "secret/apps/PRIVATE-PATH"}],
            "vault_policy": [{"name": "eso-read-apps-PRIVATE-PATH"}],
        }
        live = {
            app: [{"slug": "PRIVATE-SLUG", "pk": "PRIVATE-NEW", "provider": 1}],
            provider: [{"pk": 1}, {"pk": 2}],
            group: [{"pk": "PRIVATE-GROUP"}, {"pk": "PRIVATE-UNRELATED"}],
            ent: [{"pbm_uuid": "PRIVATE-ENT", "app": "PRIVATE-NEW"},
                  {"pbm_uuid": "PRIVATE-OTHER", "app": "PRIVATE-UNRELATED"},
                  {"pbm_uuid": "PRIVATE-EXTERNAL", "app": "PRIVATE-NEW"}],
        }
        access_live = [{"id": "PRIVATE-ACCESS", "domain": "old.example.invalid"},
                       {"id": "PRIVATE-EXTERNAL", "destinations": [
                           {"type": "public", "uri": "example.example.invalid/admin"}]}]
        report = audit.application_ownership(
            "example", "example.example.invalid", ("example", "PRIVATE-SLUG"),
            {"example": owned}, owned, live, access_live, "apps/PRIVATE-PATH",
            "present", "present")
        self.assertIn("authentik-app[state=1,live=1,matched=1", report)
        self.assertIn("oidc[state=2,live=1,matched=1,outside-state-scope=0,external=0,other-module=0,missing=0,other-scope=1]", report)
        self.assertIn("entitlements[state=2,live=2,matched=1,outside-state-scope=1,external=1,other-module=0,missing=0,other-scope=1]", report)
        self.assertIn("groups-state-scope[state=2,live=1,matched=1,outside-state-scope=0,missing=1,other-scope=0]", report)
        self.assertIn("access-exact-host[state=1,live=1,matched=0,outside-state-scope=1,external=1,other-module=0,missing=0,other-scope=1]", report)
        self.assertIn("application-uuid=changed", report)
        self.assertIn("vault-secret=state-owned,metadata=present", report)
        self.assertIn("eso-policy=state-owned,live=present", report)
        self.assertNotIn("PRIVATE", report)
        self.assertNotIn("example.invalid", report)

    def test_global_ownership_other_module(self):
        counts = audit.ownership_counts([{"id": "owned"}],
            [{"slug": "owned"}, {"slug": "elsewhere"}, {"slug": "manual"}], "slug",
            all_owned=[{"id": "owned"}, {"id": "elsewhere"}])
        self.assertIn("external=1,other-module=1", counts)

    def test_successful_run_uses_correct_aggregate_keys(self):
        app = "authentik_application"
        ent = "authentik_application_entitlement"
        resources = [{"mode": "managed", "type": kind, "module": "module.gatus",
                      "instances": [{"attributes": attrs}]} for kind, attrs in [
            (app, {"id": "PRIVATE-SLUG", "uuid": "PRIVATE-UUID"}),
            (ent, {"id": "PRIVATE-ENT"})]]
        state = {"version": 4, "resources": resources}
        env = {"TF_VAR_domain": "example.invalid", "TF_VAR_cloudflare_api_token": "PRIVATE",
               "TF_VAR_cloudflare_account_id": "PRIVATE", "TF_VAR_cloudflare_zone_id": "PRIVATE",
               "TF_VAR_cloudflare_tunnel_id": "PRIVATE", "TF_VAR_authentik_token": "PRIVATE",
               "TF_VAR_authentik_url": "https://example.invalid", "AUDIT_VAULT_TOKEN": "PRIVATE",
               "TF_VAR_vault_address": "https://example.invalid"}
        def ak_list(base, path, token):
            return {
                "core/applications/": [{"slug": "PRIVATE-SLUG", "pk": "PRIVATE-UUID", "provider": None}],
                "core/application_entitlements/": [{"pbm_uuid": "PRIVATE-ENT", "app": "PRIVATE-UUID"}],
            }.get(path, [])
        output = io.StringIO()
        with patch.dict(audit.os.environ, env, clear=True), \
             patch.object(audit, "snapshot", return_value=(state, b"hash")), \
             patch.object(audit, "declared", return_value=({"gatus": ("http://example", False)}, set())), \
             patch.object(audit, "oidc_declarations", return_value={"gatus": ("gatus", "PRIVATE-SLUG")}), \
             patch.object(audit, "vault_paths", return_value={}), \
             patch.object(audit, "cf_list", return_value=[]), \
             patch.object(audit, "cf_get", return_value={"result": {"config": {"ingress": [{"service": "http_status:404"}]}}}), \
             patch.object(audit, "authentik_list", side_effect=ak_list), redirect_stdout(output):
            self.assertEqual(audit.run(), 0)
        report = output.getvalue()
        self.assertIn("Authentik Applications matched to state: 1", report)
        self.assertIn("Authentik Entitlements matched to state: 1", report)
        self.assertIn("Ownership gatus: authentik-app[state=1,live=1,matched=1", report)
        self.assertNotIn("PRIVATE", report)
        self.assertNotIn("example.invalid", report)

    def test_unavailable_not_empty_and_no_oidc(self):
        report = audit.application_ownership("example", "example.invalid", None,
            None, None, {}, None, "services/example", "not-checked", "not-checked")
        self.assertIn("oidc=not-declared", report)
        self.assertIn("access-exact-host[state=not-checked,live=not-checked]", report)
        self.assertIn("vault-secret=not-checked,metadata=not-checked", report)
        self.assertIn("eso-policy=manual-review", report)

    def test_access_scope_is_exact_and_public_only(self):
        host = "app.example.invalid"
        self.assertTrue(audit.access_host_matches({"domain": host + "/admin"}, host))
        self.assertTrue(audit.access_host_matches({"self_hosted_domains": [host]}, host))
        self.assertTrue(audit.access_host_matches({"destinations": [
            {"type": "public", "uri": "https://" + host + "/admin"}]}, host))
        self.assertFalse(audit.access_host_matches({"domain": "*.example.invalid"}, host))
        self.assertFalse(audit.access_host_matches({"domain": host, "destinations": [
            {"type": "private", "uri": host}]}, host))

    def test_no_sensitive_values_in_output(self):
        state = {"version":4,"resources":[{"mode":"managed","type":"cloudflare_dns_record",
                  "module":"module.PRIVATE","instances":[{"attributes":{"secret":"PRIVATE"}}]}]}
        env = {"TF_VAR_domain": "example.invalid", "TF_VAR_cloudflare_api_token":"PRIVATE",
               "TF_VAR_cloudflare_account_id":"PRIVATE", "TF_VAR_cloudflare_zone_id":"PRIVATE",
               "TF_VAR_cloudflare_tunnel_id":"PRIVATE", "TF_VAR_authentik_token":"PRIVATE",
               "TF_VAR_authentik_url":"https://example.invalid"}
        output = io.StringIO()
        with patch.dict(audit.os.environ, env, clear=True), \
             patch.object(audit, "snapshot", return_value=(state, b"hash")), \
             patch.object(audit, "cf_list", side_effect=audit.Unavailable("PRIVATE")), \
             patch.object(audit, "cf_get", side_effect=ValueError("PRIVATE")), \
             patch.object(audit, "authentik_list", side_effect=RuntimeError("PRIVATE")), \
             redirect_stdout(output):
            self.assertEqual(audit.run(), 2)
        self.assertNotIn("PRIVATE", output.getvalue())
        self.assertNotIn("example.invalid", output.getvalue())
        self.assertIn("INCOMPLETE", output.getvalue())

    def test_http_requires_explicit_internal_exception(self):
        with self.assertRaisesRegex(audit.Unavailable, "https-required"):
            audit.endpoint("http://example.invalid", True)
        with self.assertRaisesRegex(audit.Unavailable, "invalid-endpoint"):
            audit.endpoint("https://user:password@example.invalid")


if __name__ == "__main__":
    unittest.main()
