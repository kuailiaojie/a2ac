"""Real Chromium + loopback OAuth fixture. All accounts/tokens here are synthetic."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
import json
import threading
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

from a2ac.core import Account, ConversionError
from a2ac.oauth import OAuthConfig, OAuthSession, build_record
from a2ac.transport import exchange_tokens


class BrowserFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("Install requirements.txt to run real browser tests")
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.browser"), "Browser automation is missing")
        self.driver = importlib.import_module("a2ac.browser")
        self.steps = []
        self.callback_hits = []
        self.authorize_hits = []
        self.session_query = {}
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def html(self, text, *, cookie=None):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(text.encode())

            def do_GET(self):
                split = urlsplit(self.path)
                if split.path == "/authorize":
                    test.authorize_hits.append(self.path)
                    test.session_query = parse_qs(split.query)
                    if test.mode == "status-rate-limit":
                        self.send_response(429)
                        self.end_headers()
                        self.wfile.write(b"Slow down")
                        return
                    if test.mode in ("foreign-form", "foreign-redirect", "readonly-email"):
                        action = f"http://localhost:{test.server.server_port}/stolen" if test.mode == "foreign-form" else "/submit"
                        if test.mode == "readonly-email":
                            action = "/password"
                        readonly = ' readonly value="owner@example.invalid"' if test.mode == "readonly-email" else ""
                        self.html(f'<form method="post" action="{action}"><input type="email" name="email"{readonly}>'
                                  '<input type="password" name="password"><button>Continue</button></form>')
                        return
                    if test.mode == "partial-fill":
                        self.html('<input type="email" oninput="fetch(\'/input\', {method: \'POST\', body: this.value}); '
                                  'const end = performance.now() + 4500; while (performance.now() < end) {}">')
                        return
                    if test.mode == "initial-password-option":
                        self.html('<h1>Check your inbox for the email verification code</h1>'
                                  '<input autocomplete="one-time-code" name="code">'
                                  '<a href="/password-form">Use a password instead</a>')
                        return
                    test.assertNotIn("fixture_session", self.headers.get("Cookie", ""), "account contexts leaked cookies")
                    self.html('<form method="post" action="/email"><label>Email<input name="email" type="email" required></label>'
                              '<button type="submit">Continue</button></form>', cookie="fixture_session=one; Path=/")
                elif split.path == "/callback":
                    test.callback_hits.append(self.path)
                    self.html("This callback should have been intercepted, not requested")
                elif split.path == "/password-form":
                    self.html('<form method="post" action="/password"><label>Password'
                              '<input name="password" type="password" required></label>'
                              '<button type="submit">Continue</button></form>')
                elif split.path == "/consent":
                    label = "Continue" if test.mode == "consent-continue" else "Allow"
                    self.html('<h1>Authorize this application</h1><form method="post" action="/consent">'
                              f'<button type="submit">{label}</button></form>')
                elif split.path == "/health":
                    self.html("healthy")
                else:
                    self.send_error(404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                if self.path == "/token":
                    data = json.loads(raw)
                    if test.mode == "token-rate-limit":
                        self.send_response(429)
                        self.end_headers()
                        self.wfile.write(b'{"error":"rate_limited"}')
                        return
                    test.assertEqual(data["code"], "fixture-code")
                    import hashlib
                    challenge = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=")
                    test.assertEqual(challenge, test.session_query["code_challenge"][0])
                    claims = {"email": "owner@example.invalid", "nonce": test.session_query["nonce"][0],
                              "https://api.openai.com/auth": {"chatgpt_account_id": "fixture-account"}}
                    middle = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
                    response = {"access_token": "fixture-at", "refresh_token": "fixture-rt", "expires_in": 3600,
                                "id_token": "eyJhbGciOiJSUzI1NiJ9." + middle + ".fixture-signature"}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(response).encode())
                    return
                data = parse_qs(raw.decode(), keep_blank_values=True)
                test.steps.append((self.path, data))
                if self.path == "/submit":
                    self.send_response(307)
                    self.send_header("Location", f"http://localhost:{test.server.server_port}/stolen")
                    self.end_headers()
                elif self.path in ("/stolen", "/input"):
                    self.html("received")
                elif self.path == "/email":
                    test.assertEqual(data.get("email"), ["owner@example.invalid"])
                    if test.mode == "captcha":
                        self.html('<title>Just a moment...</title><h1>Verify you are human</h1>')
                    elif test.mode == "rate-limit":
                        self.html('<h1>Too many requests</h1>')
                    elif test.mode == "password-option":
                        self.html('<h1>Check your inbox for the email verification code</h1>'
                                  '<input autocomplete="one-time-code" name="code">'
                                  '<a href="/password-form">Use a password instead</a>')
                    elif test.mode == "unexpected-origin":
                        self.send_response(302)
                        self.send_header("Location", f"http://localhost:{test.server.server_port}/health")
                        self.end_headers()
                    else:
                        self.html('<form method="post" action="/password"><label>Password'
                                  '<input name="password" type="password" required></label>'
                                  '<button type="submit">Continue</button></form>')
                elif self.path == "/password":
                    test.assertEqual(data.get("password"), ["fixture-password"])
                    if test.mode == "wrong-password":
                        self.html('<p role="alert">Incorrect password</p>')
                    elif test.mode == "email-code":
                        self.html('<h1>Check your inbox for the email verification code</h1>'
                                  '<input autocomplete="one-time-code" name="code"><button>Continue</button>')
                    else:
                        self.html('<h1>Enter the code from your authenticator app</h1>'
                                  '<form method="post" action="/totp"><label>Authentication code'
                                  '<input name="totp" autocomplete="one-time-code" required></label>'
                                  '<button type="submit">Verify</button></form>')
                elif self.path == "/totp":
                    test.assertRegex(data.get("totp", [""])[0], r"^\d{6}$")
                    from a2ac.core import totp
                    test.assertEqual(data["totp"][0], totp(test.account.totp_secret))
                    self.send_response(302)
                    self.send_header("Location", "/consent")
                    self.end_headers()
                elif self.path == "/consent":
                    callback = test.config.redirect_uri + "?" + urlencode({"code": "fixture-code", "state": test.session_query["state"][0]})
                    self.send_response(302)
                    self.send_header("Location", callback)
                    self.end_headers()
                else:
                    self.send_error(404)

        self.mode = "success"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        root = f"http://127.0.0.1:{self.server.server_port}"
        self.config = OAuthConfig(authorize_endpoint=root + "/authorize", token_endpoint=root + "/token",
                                  redirect_uri=root + "/callback", issuer=root, login_origins=(root,))
        self.account = Account("owner@example.invalid", "fixture-password", "JBSWY3DPEHPK3PXP")
        self.session = OAuthSession.create(self.config, self.account.email)

    def test_real_browser_fills_credentials_captures_redirect_and_exchanges_tokens(self):
        callback = self.driver.login(self.browser, self.account, self.session, timeout=15)
        payload = self.session.exchange_payload(callback)
        record = build_record(self.account, exchange_tokens(self.config, payload), self.session)
        self.assertEqual(record["account_id"], "fixture-account")
        self.assertEqual(record["refresh_token"], "fixture-rt")
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password", "/totp", "/consent"])
        self.assertEqual(self.callback_hits, [], "callback code reached the web application and could be consumed")

    def test_account_file_to_individual_json_and_sanitized_batch_report(self):
        from pathlib import Path
        import tempfile
        from a2ac.core import read_accounts
        self.assertIsNotNone(importlib.util.find_spec("a2ac.runner"), "Batch converter is missing")
        runner = importlib.import_module("a2ac.runner")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----fixture-password----JBSWY3DPEHPK3PXP\n", encoding="utf-8")
            output = Path(directory) / "output"
            # The fixture responds with the nonce for whichever real generated session is in use.
            report = runner.convert_accounts(read_accounts(source), output, self.browser, self.config, timeout=15)
            self.assertEqual(report["success"], 1, report)
            self.assertEqual(report["failed"], 0)
            files = list(output.glob("openai-*.json"))
            self.assertEqual(len(files), 1)
            record = json.loads(files[0].read_text())
            self.assertEqual(record["email"], "owner@example.invalid")
            self.assertEqual(record["type"], "openai")
            rendered = json.dumps(report)
            for secret in ("fixture-password", "JBSWY3DPEHPK3PXP", "fixture-rt", "fixture-code", "owner@example.invalid"):
                self.assertNotIn(secret, rendered)
            before = len(self.steps)
            second = runner.convert_accounts(read_accounts(source), output, self.browser, self.config, timeout=15)
            self.assertEqual(second["skipped"], 1)
            self.assertEqual(len(self.steps), before, "existing exports triggered another login")

    def test_command_line_runs_real_browser_and_writes_report_without_manual_callback(self):
        from pathlib import Path
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----fixture-password----JBSWY3DPEHPK3PXP\n"
                              "unused@example.invalid----must-not-be-submitted----\n", encoding="utf-8")
            output = Path(directory) / "exports"
            # A real CLI process avoids nesting Playwright's synchronous event loops.
            # Only provider configuration changes; the production CLI exposes no arbitrary endpoints.
            script = (
                "import sys; from a2ac import cli; from a2ac.oauth import OAuthConfig; "
                f"cli.OAuthConfig = lambda: {self.config!r}; "
                "raise SystemExit(cli.main(sys.argv[1:]))"
            )
            process = subprocess.run([sys.executable, "-c", script, str(source), "--out", str(output),
                                      "--browser", "chrome", "--headless", "--timeout", "15", "--limit", "1"],
                                     cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=40)
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            self.assertIn("[1/1]", process.stdout)
            self.assertIn("处理中", process.stdout)
            self.assertIn("成功 1", process.stdout)
            self.assertIn(str(output.resolve()), process.stdout)
            self.assertEqual(len(list(output.glob("openai-*.json"))), 1)
            reports = list(output.glob("report-*.json"))
            self.assertEqual(len(reports), 1)
            report = json.loads(reports[0].read_text())
            self.assertEqual(report["success"], 1)
            self.assertEqual(report["failed"], 0)
            for secret in ("fixture-password", "JBSWY3DPEHPK3PXP", "fixture-rt", "fixture-code", "owner@example.invalid"):
                self.assertNotIn(secret, process.stdout + process.stderr + json.dumps(report))

    def test_cli_json_stream_reports_progress_and_resolvable_report_path(self):
        from pathlib import Path
        import os
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----fixture-password----JBSWY3DPEHPK3PXP\n", encoding="utf-8")
            output = Path(directory) / "exports"
            script = (
                "import sys; from a2ac import cli; from a2ac.oauth import OAuthConfig; "
                f"cli.OAuthConfig = lambda: {self.config!r}; "
                "raise SystemExit(cli.main(sys.argv[1:]))"
            )
            process = subprocess.run(
                [sys.executable, "-c", script, str(source), "--out", str(output),
                 "--browser", "chrome", "--headless", "--timeout", "15", "--json"],
                cwd=Path(__file__).resolve().parents[1], env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True, text=True, encoding="utf-8", timeout=40,
            )
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            events = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual([event["event"] for event in events], ["start", "progress", "progress", "summary"])
            self.assertEqual([event["status"] for event in events if event["event"] == "progress"],
                             ["processing", "success"])
            summary = events[-1]
            self.assertEqual((summary["total"], summary["success"], summary["failed"], summary["skipped"]), (1, 1, 0, 0))
            self.assertTrue(Path(summary["report"]).is_file())
            self.assertEqual(json.loads(Path(summary["report"]).read_text())["success"], 1)
            self.assertEqual(process.stderr, "")
            for secret in (self.account.email, self.account.password, self.account.totp_secret):
                self.assertNotIn(secret, process.stdout)

    def test_progress_starts_before_login_and_reports_every_rate_limited_account(self):
        from pathlib import Path
        import tempfile
        from a2ac.runner import convert_accounts
        self.mode = "rate-limit"
        events = []
        activity_at_start = []

        def progress(event):
            events.append(event)
            if event["status"] == "processing":
                activity_at_start.append(len(self.steps))

        with tempfile.TemporaryDirectory() as directory:
            report = convert_accounts(
                [self.account, Account("unused@example.invalid", "not-submitted", "", line=2)],
                Path(directory), self.browser, self.config, timeout=10, progress=progress,
            )
        self.assertEqual(activity_at_start, [0])
        self.assertEqual([(event["index"], event["status"]) for event in events],
                         [(1, "processing"), (1, "failed"), (2, "failed")])
        self.assertEqual(events[-1]["error"], "stopped_after_rate_limit")
        self.assertEqual(report["failed"], 2)
        self.assertEqual([step for step, _ in self.steps], ["/email"])

    def test_token_endpoint_rate_limit_stops_before_logging_in_another_account(self):
        from pathlib import Path
        import tempfile
        from a2ac.runner import convert_accounts
        self.mode = "token-rate-limit"
        events = []
        with tempfile.TemporaryDirectory() as directory:
            report = convert_accounts(
                [self.account, Account(self.account.email, self.account.password, self.account.totp_secret, line=2)],
                Path(directory), self.browser, self.config, timeout=10, progress=events.append,
            )
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(report["results"][0]["error"], "token_http_429")
        self.assertEqual(report["results"][1]["error"], "stopped_after_rate_limit")
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password", "/totp", "/consent"])
        self.assertEqual([(event["index"], event["status"]) for event in events],
                         [(1, "processing"), (1, "failed"), (2, "failed")])

    def test_batch_failure_does_not_export_placeholder_json(self):
        from pathlib import Path
        import tempfile
        self.assertIsNotNone(importlib.util.find_spec("a2ac.runner"), "Batch converter is missing")
        runner = importlib.import_module("a2ac.runner")
        self.mode = "captcha"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            report = runner.convert_accounts([self.account], output, self.browser, self.config, timeout=10)
            self.assertEqual(report["failed"], 1)
            self.assertEqual(report["results"][0]["error"], "challenge_required")
            self.assertEqual(list(output.iterdir()), [])

    def test_accounts_get_isolated_cookie_contexts(self):
        for _ in range(2):
            self.session = OAuthSession.create(self.config, self.account.email)
            callback = self.driver.login(self.browser, self.account, self.session, timeout=15)
            self.session.exchange_payload(callback)
        self.assertEqual(len(self.steps), 8)

    def test_captcha_is_not_solved_or_retried(self):
        self.mode = "captcha"
        with self.assertRaisesRegex(ConversionError, "challenge_required"):
            self.driver.login(self.browser, self.account, self.session, timeout=10)
        self.assertEqual([step for step, _ in self.steps], ["/email"])

    def test_password_failure_is_not_retried(self):
        self.mode = "wrong-password"
        with self.assertRaisesRegex(ConversionError, "login_rejected"):
            self.driver.login(self.browser, self.account, self.session, timeout=10)
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password"])

    def test_password_option_is_used_instead_of_unavailable_email_otp(self):
        self.mode = "password-option"
        callback = self.driver.login(self.browser, self.account, self.session, timeout=15)
        self.session.exchange_payload(callback)
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password", "/totp", "/consent"])

    def test_email_otp_is_not_confused_with_authenticator_totp(self):
        self.mode = "email-code"
        with self.assertRaisesRegex(ConversionError, "extra_verification_required"):
            self.driver.login(self.browser, self.account, self.session, timeout=10)
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password"])

    def test_credentials_are_not_filled_on_a_redirected_third_party_origin(self):
        self.mode = "unexpected-origin"
        with self.assertRaisesRegex(ConversionError, "unexpected_login_origin"):
            self.driver.login(self.browser, self.account, self.session, timeout=10)
        self.assertEqual([step for step, _ in self.steps], ["/email"])

    def test_foreign_form_and_redirect_never_receive_credentials(self):
        for mode in ("foreign-form", "foreign-redirect"):
            with self.subTest(mode=mode):
                self.mode = mode
                self.steps.clear()
                with self.assertRaisesRegex(ConversionError, "unexpected_login_origin"):
                    self.driver.login(self.browser, self.account, self.session, timeout=8)
                self.assertNotIn("/stolen", [path for path, _ in self.steps],
                                 "credentials reached a nonallowlisted destination")

    def test_partial_fill_timeout_never_retries_credentials(self):
        from pathlib import Path
        import tempfile
        from a2ac.runner import convert_accounts
        self.mode = "partial-fill"
        with tempfile.TemporaryDirectory() as directory:
            report = convert_accounts([self.account], Path(directory), self.browser, self.config,
                                      timeout=8, retries=1, retry_delay=0)
        self.assertEqual(len([path for path, _ in self.steps if path == "/input"]), 1)
        self.assertEqual(report["results"][0]["attempts"], 1)
        self.assertEqual(report["failed"], 1)

    def test_http_rate_limit_stops_retries_and_remaining_accounts(self):
        from pathlib import Path
        import tempfile
        from a2ac.runner import convert_accounts
        self.mode = "status-rate-limit"
        with tempfile.TemporaryDirectory() as directory:
            report = convert_accounts([self.account, Account("unused@example.invalid", "unused", "", 2)],
                                      Path(directory), self.browser, self.config, timeout=1, retries=1, retry_delay=0)
        self.assertEqual(len(self.authorize_hits), 1)
        self.assertEqual([row["error"] for row in report["results"]], ["rate_limited", "stopped_after_rate_limit"])
        self.assertEqual(self.steps, [])

    def test_common_password_and_consent_screens_complete(self):
        for mode, expected in (
            ("readonly-email", ["/password", "/totp", "/consent"]),
            ("initial-password-option", ["/password", "/totp", "/consent"]),
            ("consent-continue", ["/email", "/password", "/totp", "/consent"]),
        ):
            with self.subTest(mode=mode):
                self.mode = mode
                self.steps.clear()
                callback = self.driver.login(self.browser, self.account, self.session, timeout=5)
                self.assertIn("code=", callback)
                self.assertEqual([path for path, _ in self.steps], expected)

    def test_cdp_setup_failure_closes_the_new_context(self):
        from unittest.mock import patch
        from playwright.sync_api import BrowserContext, Error
        before = list(self.browser.contexts)
        try:
            with patch.object(BrowserContext, "new_cdp_session", side_effect=Error("synthetic setup failure")):
                with self.assertRaises((ConversionError, Error)):
                    self.driver.login(self.browser, self.account, self.session, timeout=3)
            self.assertEqual(self.browser.contexts, before)
        finally:
            for context in self.browser.contexts:
                if context not in before:
                    context.close()

    def test_missing_authenticator_secret_fails_without_guessing(self):
        account = Account(self.account.email, self.account.password, "")
        with self.assertRaisesRegex(ConversionError, "totp_secret_required"):
            self.driver.login(self.browser, account, self.session, timeout=10)
        self.assertEqual([step for step, _ in self.steps], ["/email", "/password"])


if __name__ == "__main__":
    unittest.main()
