"""Loopback HTTP API checks: auth, origin, bounded inputs and credential-free state."""
import importlib
import importlib.util
import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class WebAPITests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.webui"), "Local WebUI is missing")
        self.web = importlib.import_module("a2ac.webui")
        self.server = self.web.create_server(port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, *, auth=True, headers=None):
        merged = {"Authorization": "Bearer " + self.server.token} if auth else {}
        merged.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            merged["Content-Type"] = "application/json"
        request = Request(self.base + path, data=data, headers=merged)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def test_api_rejects_missing_session_and_foreign_origin(self):
        status, _, _ = self.request("/api/state", auth=False)
        self.assertEqual(status, 401)
        status, _, _ = self.request("/api/state", headers={"Origin": "https://example.invalid"})
        self.assertEqual(status, 403)
        status, _, _ = self.request("/api/state", headers={"Host": "evil.example.invalid"})
        self.assertEqual(status, 403)

    def test_validation_never_echoes_input_and_does_not_create_a_job(self):
        status, headers, raw = self.request("/api/validate", {"text": "owner@example.invalid----private-pass----\n"})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw), {"valid": True, "total": 1, "lines": [1]})
        self.assertEqual(headers["Cache-Control"], "no-store")
        _, _, state = self.request("/api/state")
        self.assertEqual(json.loads(state)["jobs"], [])
        for secret in (b"owner@example.invalid", b"private-pass"):
            self.assertNotIn(secret, raw + state)

    def test_invalid_input_reports_line_and_safe_error(self):
        status, _, raw = self.request("/api/validate", {"text": "\nprivate-invalid-record"})
        self.assertEqual(status, 400)
        data = json.loads(raw)
        self.assertEqual(data["error"], "invalid_record")
        self.assertEqual(data["line"], 2)
        self.assertNotIn(b"private-invalid-record", raw)

    def test_job_options_are_validated_before_launching_any_browser(self):
        status, _, raw = self.request("/api/jobs", {"text": "owner@example.invalid----private-pass----\n", "options": {"proxy": {"server": "http://user:example-pass@localhost:8080"}}})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"], "invalid_proxy")
        _, _, state = self.request("/api/state")
        self.assertEqual(json.loads(state)["jobs"], [])
        self.assertNotIn(b"example-pass", raw + state)

    def test_static_pages_have_strict_browser_headers_and_no_api_token(self):
        status, headers, raw = self.request("/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertNotIn(self.server.token.encode(), raw)
        status, _, _ = self.request("/assets/../../a2ac/oauth.py", auth=False)
        self.assertEqual(status, 404)

    def test_disconnected_browser_does_not_emit_a_server_traceback(self):
        class DisconnectedBrowser:
            def write(self, data):
                raise ConnectionAbortedError("browser tab closed")

        handler = self.web.Handler.__new__(self.web.Handler)
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET /api/state HTTP/1.1"
        handler.command = "GET"
        handler.wfile = DisconnectedBrowser()
        try:
            handler._reply(200, {"jobs": []})
        except ConnectionError:
            self.fail("A closed browser connection escaped response handling")

    def test_unknown_report_is_not_an_arbitrary_file_download(self):
        status, _, raw = self.request("/api/jobs/unknown/report")
        self.assertEqual(status, 404)
        self.assertNotIn(b"Traceback", raw)


if __name__ == "__main__":
    unittest.main()
