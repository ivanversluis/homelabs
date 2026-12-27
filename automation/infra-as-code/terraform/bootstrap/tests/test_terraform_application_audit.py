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
            self.assertEqual(len(audit.authentik_list("https://example.invalid", "test/", "PRIVATE")), 1)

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
