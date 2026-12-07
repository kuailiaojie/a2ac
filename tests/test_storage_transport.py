"""Real local HTTP and real filesystem checks; no calls to OpenAI."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest

from a2ac.core import ConversionError
from a2ac.oauth import OAuthConfig


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.storage"), "Storage is missing")
        self.storage = importlib.import_module("a2ac.storage")

    def test_output_is_valid_json_and_cannot_escape_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            target = self.storage.account_path(Path(directory), "../../owner+one@example.invalid")
            self.assertEqual(target.parent, Path(directory))
            self.storage.write_json(target, {"access_token": "private-value"})
            self.assertEqual(json.loads(target.read_text()), {"access_token": "private-value"})
            self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_existing_file_is_not_overwritten_without_explicit_option(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "token.json"
            target.write_text("original", encoding="utf-8")
            with self.assertRaisesRegex(ConversionError, "output_exists"):
                self.storage.write_json(target, {"new": True})
            self.assertEqual(target.read_text(), "original")
            self.storage.write_json(target, {"new": True}, overwrite=True)
            self.assertEqual(json.loads(target.read_text()), {"new": True})

    def test_output_preflight_creates_directory_without_leaving_probe_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "nested" / "exports"
            prepare = getattr(self.storage, "prepare_output", None)
            self.assertTrue(callable(prepare), "Output preflight is missing")
            prepare(output)
            self.assertTrue(output.is_dir())
            self.assertEqual(list(output.iterdir()), [])

    def test_output_preflight_rejects_a_file_without_replacing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "existing.txt"
            output.write_text("original", encoding="utf-8")
            prepare = getattr(self.storage, "prepare_output", None)
            self.assertTrue(callable(prepare), "Output preflight is missing")
            with self.assertRaisesRegex(ConversionError, "output_unwritable"):
                prepare(output)
            self.assertEqual(output.read_text(), "original")

    @unittest.skipUnless(__import__("os").name == "nt", "NTFS junction regression is Windows-specific")
    def test_junction_outputs_and_ancestors_are_rejected_before_writing(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target"
            target.mkdir()
            junction = root / "junction"
            subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)],
                           check=True, capture_output=True)
            try:
                for folder in (junction, junction / "nested"):
                    with self.subTest(folder=folder.name):
                        with self.assertRaisesRegex(ConversionError, "unsafe_output_path"):
                            self.storage.prepare_output(folder)
                        with self.assertRaisesRegex(ConversionError, "unsafe_output_path"):
                            self.storage.write_json(folder / "synthetic.json", {"token": "synthetic"})
                self.assertEqual(list(target.iterdir()), [])
            finally:
                os.rmdir(junction)

    def test_case_insensitive_accounts_have_same_stable_target(self):
        folder = Path("output")
        self.assertEqual(self.storage.account_path(folder, "Owner@example.invalid"),
                         self.storage.account_path(folder, "owner@example.invalid"))
        self.assertNotEqual(self.storage.account_path(folder, "owner+1@example.invalid"),
                            self.storage.account_path(folder, "owner+2@example.invalid"))


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.transport"), "Token transport is missing")
        self.transport = importlib.import_module("a2ac.transport")
        self.requests = []
        observed = self.requests

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                observed.append((self.path, body))
                if self.path == "/redirect":
                    self.send_response(307)
                    self.send_header("Location", "/stolen")
                    self.end_headers()
                    return
                status, raw = (200, b'{"access_token":"fixture-at","expires_in":3600}')
                if self.path == "/error":
                    status, raw = 401, b'{"error":"do-not-log-PRIVATE-PAYLOAD"}'
                elif self.path == "/bad-json":
                    raw = b'<html>not json</html>'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.root = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_posts_real_authorization_payload_and_reads_json(self):
        payload = {"code": "fixture-code", "code_verifier": "fixture-verifier", "grant_type": "authorization_code"}
        config = OAuthConfig(token_endpoint=self.root + "/token")
        result = self.transport.exchange_tokens(config, payload)
        self.assertEqual(result["access_token"], "fixture-at")
        self.assertEqual(self.requests, [("/token", payload)])

    def test_fixed_proxy_is_used_even_when_environment_requests_a_bypass(self):
        import os
        from unittest.mock import patch
        from a2ac.runtime import ProxyConfig
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            result = self.transport.exchange_tokens(
                OAuthConfig(token_endpoint="http://localhost:1/never-direct"), {"code": "synthetic-code"},
                proxy=ProxyConfig.parse(self.root),
            )
        self.assertTrue(result["access_token"])
        self.assertEqual(self.requests[0][0], "http://localhost:1/never-direct")

    def test_dead_fixed_proxy_never_falls_back_to_direct_token_endpoint(self):
        from a2ac.runtime import ProxyConfig
        import socket
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()
        with self.assertRaisesRegex(ConversionError, "token_network_error"):
            self.transport.exchange_tokens(OAuthConfig(token_endpoint=self.root + "/token"), {"code": "synthetic-code"},
                                           proxy=ProxyConfig.parse(f"http://127.0.0.1:{port}"), timeout=2)
        self.assertEqual(self.requests, [])

    def test_never_follows_token_endpoint_redirects(self):
        with self.assertRaisesRegex(ConversionError, "token_http_307"):
            self.transport.exchange_tokens(OAuthConfig(token_endpoint=self.root + "/redirect"), {"code": "secret"})
        self.assertEqual([path for path, _ in self.requests], ["/redirect"])

    def test_provider_errors_and_non_json_are_sanitized(self):
        for path, expected in [("/error", "token_http_401"), ("/bad-json", "invalid_token_response")]:
            with self.subTest(path=path):
                with self.assertRaisesRegex(ConversionError, expected) as raised:
                    self.transport.exchange_tokens(OAuthConfig(token_endpoint=self.root + path), {"code": "secret"})
                self.assertNotIn("PRIVATE", str(raised.exception))

    def test_rejects_plain_http_to_remote_hosts(self):
        with self.assertRaisesRegex(ConversionError, "insecure_token_endpoint"):
            self.transport.exchange_tokens(OAuthConfig(token_endpoint="http://example.invalid/token"), {"code": "secret"})


if __name__ == "__main__":
    unittest.main()
