"""Tests for unifi_backup.py. Run from automation/unifi-backup/:  python3 -m unittest -v

The fixtures are made-up sample data shaped like UniFi API responses, not a real config.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import unifi_backup as ub  # noqa: E402

FIX = HERE / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


class CleanTests(unittest.TestCase):
    def test_secrets_are_redacted_everywhere(self):
        wifi = ub.clean(ub.unwrap(load("wlanconf.json")))
        text = json.dumps(wifi)
        self.assertNotIn("correct-horse", text)
        self.assertNotIn("radius-shared", text)
        self.assertEqual(wifi[0]["x_passphrase"], ub.REDACTED)
        self.assertEqual(wifi[0]["radius"]["x_secret"], ub.REDACTED)

    def test_empty_secrets_stay_empty(self):
        # An empty secret field reveals nothing; keeping it shows the setting is unused.
        self.assertEqual(ub.clean({"x_password": ""}), {"x_password": ""})

    def test_volatile_fields_dropped(self):
        self.assertEqual(ub.clean({"name": "a", "last_seen": 123, "uptime": 9}), {"name": "a"})

    def test_reordering_in_the_ui_is_not_a_change(self):
        nets = ub.unwrap(load("networkconf.json"))
        self.assertEqual(ub.render(ub.clean(nets)), ub.render(ub.clean(list(reversed(nets)))))

    def test_firewall_policies_keep_rule_order_by_index(self):
        policies = ub.clean(load("firewall-policies.json"))
        self.assertEqual([p["index"] for p in policies], [2, 10, 10000])

    def test_unwrap_handles_both_response_shapes(self):
        self.assertEqual(ub.unwrap({"meta": {"rc": "ok"}, "data": [1]}), [1])
        self.assertEqual(ub.unwrap([1, 2]), [1, 2])


class GitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_change_detection_and_commit(self):
        ub.ensure_repo(self.repo)
        sections = {"networks": ub.clean(ub.unwrap(load("networkconf.json")))}
        self.assertEqual(ub.write_sections(self.repo, sections), ["networks.json"])
        ub.git(self.repo, "add", "-A")
        ub.git(self.repo, "commit", "-q", "-m", "baseline")

        # Same data again: nothing to do.
        self.assertEqual(ub.write_sections(self.repo, sections), [])

        # Someone adds a VLAN.
        sections["networks"].append({"name": "Cameras", "vlan": 60, "purpose": "corporate"})
        sections["networks"] = ub.clean(sections["networks"])
        self.assertEqual(ub.write_sections(self.repo, sections), ["networks.json"])
        ub.git(self.repo, "add", "-A")
        self.assertIn("networks.json: +", ub.summarise(self.repo, ["networks.json"]))


class FakeUniFi(BaseHTTPRequestHandler):
    """Pretends to be a UniFi OS gateway: login sets a cookie and CSRF token."""

    def log_message(self, *args):
        pass

    def _send(self, code, body=None, headers=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/auth/login" and body.get("password") == "view-only-pass":
            self._send(200, {"ok": True}, {"Set-Cookie": "TOKEN=abc; Path=/", "X-CSRF-Token": "csrf123"})
        else:
            self._send(401)

    def do_GET(self):
        if "TOKEN=abc" not in self.headers.get("Cookie", ""):
            return self._send(401)
        routes = {
            "/proxy/network/api/s/default/rest/networkconf": load("networkconf.json"),
            "/proxy/network/v2/api/site/default/firewall-policies": load("firewall-policies.json"),
        }
        if self.path in routes:
            self._send(200, routes[self.path])
        else:
            self._send(404)


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeUniFi)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def cfg(self, **extra):
        cfg = {"UNIFI_URL": self.base, "UNIFI_SITE": "default", "UNIFI_USERNAME": "backup",
               "UNIFI_PASSWORD": "view-only-pass", "SECTIONS": "networks,firewall-policies,port-forwards"}
        cfg.update(extra)
        return cfg

    def test_login_then_fetch_skips_missing_sections(self):
        client = ub.UniFiClient(self.cfg())
        client.login()
        self.assertEqual(client.csrf, "csrf123")
        sections, warnings = ub.fetch_all(client, self.cfg())
        self.assertEqual(set(sections), {"networks", "firewall-policies"})
        self.assertTrue(any("port-forwards" in w for w in warnings))

    def test_bad_password_is_a_clear_error(self):
        client = ub.UniFiClient(self.cfg(UNIFI_PASSWORD="wrong"))
        with self.assertRaisesRegex(RuntimeError, "login failed"):
            client.login()


class ConfigTests(unittest.TestCase):
    def test_requires_https_and_credentials(self):
        problems = ub.validate_config({"UNIFI_URL": "http://192.168.0.1"})
        self.assertEqual(len(problems), 2)

    def test_env_overrides_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write('UNIFI_URL="https://192.168.0.1"\nUNIFI_SITE=default\n')
        import os
        os.environ["UNIFI_SITE"] = "lab"
        try:
            self.assertEqual(ub.load_config(f.name)["UNIFI_SITE"], "lab")
        finally:
            del os.environ["UNIFI_SITE"]
            Path(f.name).unlink()


if __name__ == "__main__":
    unittest.main()
