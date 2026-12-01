"""Local Skill clients bypass external proxies; remote configuration is preserved.

Loopback tests use a real local HTTP server. No external endpoint is contacted.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import radar
import radar_ops


class ClientProxyTest(unittest.TestCase):
    def setUp(self):
        class Handler(BaseHTTPRequestHandler):
            def reply(self, payload):
                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.server.seen.append(("GET", self.path, None))
                self.reply({"items": [{"id": 1, "title": "Synthetic local result"}], "total": 1})

            def do_PUT(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.server.seen.append(("PUT", self.path, body))
                self.reply({"id": 1, "status": "draft"})

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.seen = []
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.environment = {name: "socks5://127.0.0.1:9" for name in
            ("ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "http_proxy", "https_proxy")}
        self.environment.update(NO_PROXY="", no_proxy="", RADAR_API_URL=self.base,
            RADAR_USER_TOKEN="synthetic-user-token", RADAR_ADMIN_TOKEN="synthetic-admin-token")

    @contextlib.contextmanager
    def local_environment(self):
        # Simulate missing optional SOCKS support even on machines that install it.
        with patch.dict(os.environ, self.environment), patch.dict(sys.modules, {"socksio": None}):
            yield

    def test_skill_cli_reaches_local_api_without_socks_support(self):
        output = io.StringIO()
        with self.local_environment(), patch.object(sys, "argv", ["radar.py", "list"]), contextlib.redirect_stdout(output):
            self.assertEqual(radar.main(), 0)
        self.assertEqual(json.loads(output.getvalue())["total"], 1)
        self.assertTrue(self.server.seen[0][1].startswith("/intelligence?"))

    def test_mcp_adapter_reaches_local_api_without_socks_support(self):
        try:
            import radar_mcp
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.startswith("mcp"):
                self.skipTest("Optional requirements-mcp.txt is not installed")
            raise
        with self.local_environment():
            result = radar_mcp.call("GET", "/intelligence")
        self.assertEqual(result["total"], 1)
        self.assertEqual(self.server.seen[0][:2], ("GET", "/intelligence"))

    def test_external_import_cli_reaches_local_api_without_socks_support(self):
        data = [{"source_id": 1, "external_id": "fixture", "title": "Synthetic import",
                 "summary": "Synthetic original description", "published_at": 0}]
        path = Path(self.tmp.name) / "fixture.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        output = io.StringIO()
        with self.local_environment(), patch.object(sys, "argv", ["radar_ops.py", "import-json", str(path)]), contextlib.redirect_stdout(output):
            self.assertEqual(radar_ops.main(), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "draft")
        self.assertEqual(self.server.seen[0], ("PUT", "/admin/intelligence", data[0]))

    def test_all_supported_loopback_hosts_use_direct_transport(self):
        for base in ("http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000", "https://localhost"):
            with self.subTest(base=base), self.local_environment(), radar.api_client(base,
                    transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))) as client:
                self.assertFalse(client.trust_env)
                self.assertTrue(client.get("/health").json()["ok"])

    def test_remote_https_keeps_environment_proxy_configuration(self):
        # Construct only; no request or network connection. A remote client must
        # still honor a configured SOCKS proxy instead of silently bypassing it.
        with self.local_environment(), self.assertRaises(ImportError):
            radar.api_client("https://example.com")

    def test_remote_https_keeps_environment_ca_configuration(self):
        env = {name: "" for name in self.environment if "proxy" in name.lower()}
        env["SSL_CERT_FILE"] = str(Path(self.tmp.name) / "missing-custom-ca.pem")
        with patch.dict(os.environ, env), self.assertRaises(OSError):
            radar.api_client("https://example.com")


if __name__ == "__main__":
    unittest.main()
