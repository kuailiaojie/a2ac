"""Fixed proxies, bounded retries and cancellation use only synthetic local inputs."""
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from a2ac.core import Account, ConversionError
from a2ac.oauth import OAuthConfig
from a2ac.runner import convert_accounts


class RuntimeTests(unittest.TestCase):
    def runtime(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.runtime"), "Runtime options are missing")
        return importlib.import_module("a2ac.runtime")

    def test_proxy_rejects_embedded_credentials_remote_protocols_and_path(self):
        runtime = self.runtime()
        for url in ("socks5://localhost:1080", "http://user:private-pass@localhost:8080", "http://localhost:8080/path", "http://localhost:8080?secret=x", "http://localhost:0"):
            with self.subTest(url=url):
                with self.assertRaisesRegex(ConversionError, "invalid_proxy"):
                    runtime.ProxyConfig.parse(url)
        proxy = runtime.ProxyConfig.parse("http://127.0.0.1:7890", "private-user", "private-pass")
        self.assertEqual(proxy.browser_settings()["server"], "http://127.0.0.1:7890")
        for secret in ("private-user", "private-pass"):
            self.assertNotIn(secret, repr(proxy))

    def test_options_validate_types_ranges_and_do_not_echo_values(self):
        runtime = self.runtime()
        for options in ({"retries": 4}, {"timeout": True}, {"headless": "false"}, {"limit": 0}, {"browser": "private-value"}, {"unknown": "secret"}):
            with self.subTest(options=options):
                with self.assertRaises(ConversionError) as caught:
                    runtime.RunOptions.from_dict(options)
                self.assertNotIn("private-value", str(caught.exception))
        options = runtime.RunOptions.from_dict({"retries": 2, "output": "exports", "proxy": {"server": "http://localhost:7890", "username": "u", "password": "secret"}})
        self.assertEqual(options.retries, 2)
        self.assertNotIn("secret", json.dumps(options.public()))
        self.assertTrue(options.public()["proxy_enabled"])

    def test_transient_pre_auth_failure_retries_with_fresh_session_and_bounded_attempts(self):
        runtime = self.runtime()
        seen = []
        events = []

        def unavailable(browser, account, session, **kwargs):
            seen.append(session.state)
            raise ConversionError("browser_navigation_error", retryable=True)

        with tempfile.TemporaryDirectory() as directory, patch("a2ac.runner.login", unavailable):
            report = convert_accounts([Account("owner@example.invalid", "private-password", "", 3)], Path(directory),
                                      object(), retries=2, retry_delay=0, progress=events.append)
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["results"][0]["attempts"], 3)
        self.assertEqual(len(set(seen)), 3)
        self.assertEqual([event["delay"] for event in events if event["status"] == "retrying"], [0, 0])
        self.assertNotIn("private-password", json.dumps(report) + json.dumps(events))

    def test_non_retryable_auth_failure_never_loops_even_with_retry_budget(self):
        self.runtime()
        events = []
        with tempfile.TemporaryDirectory() as directory, patch("a2ac.runner.login", side_effect=ConversionError("login_rejected")):
            report = convert_accounts([Account("owner@example.invalid", "password", "", 1)], Path(directory), object(),
                                      retries=3, retry_delay=0, progress=events.append)
        self.assertEqual(report["results"][0]["attempts"], 1)
        self.assertNotIn("retrying", [event["status"] for event in events])

    def test_whitespace_only_existing_tokens_are_not_skipped_or_overwritten(self):
        from a2ac.storage import account_path
        account = Account("owner@example.invalid", "password", "", 1)
        with tempfile.TemporaryDirectory() as directory:
            target = account_path(Path(directory), account.email)
            for key in ("access_token", "refresh_token", "id_token"):
                with self.subTest(key=key):
                    record = {"type": "openai", "email": account.email,
                              "access_token": "synthetic-at", "refresh_token": "synthetic-rt", "id_token": "synthetic-id"}
                    record[key] = " \t\n"
                    original = json.dumps(record)
                    target.write_text(original, encoding="utf-8")
                    report = convert_accounts([account], Path(directory), object())
                    self.assertEqual(report["skipped"], 0)
                    self.assertEqual(report["results"][0]["error"], "invalid_existing_export")
                    self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_cancellation_before_start_leaves_no_exports_and_marks_remaining_cancelled(self):
        self.runtime()
        stop = threading.Event()
        stop.set()
        events = []
        with tempfile.TemporaryDirectory() as directory:
            report = convert_accounts([Account("owner@example.invalid", "password", "", 4)], Path(directory), object(),
                                      cancel=stop, progress=events.append)
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(report["cancelled"], 1)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["results"], [{"index": 1, "line": 4, "status": "cancelled"}])
        self.assertEqual(events[0]["status"], "cancelled")

    def test_cancelling_backoff_interrupts_wait_and_does_not_retry(self):
        self.runtime()
        stop = threading.Event()
        events = []

        def progress(event):
            events.append(event)
            if event["status"] == "retrying":
                stop.set()

        with tempfile.TemporaryDirectory() as directory, patch("a2ac.runner.login", side_effect=ConversionError("browser_navigation_error", retryable=True)):
            report = convert_accounts([Account("owner@example.invalid", "password", "", 1)], Path(directory), object(),
                                      retries=3, retry_delay=30, cancel=stop, progress=progress)
        self.assertEqual(report["cancelled"], 1)
        self.assertEqual(len([event for event in events if event["status"] == "processing"]), 1)


if __name__ == "__main__":
    unittest.main()
