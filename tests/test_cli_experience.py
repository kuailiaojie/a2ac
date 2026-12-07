"""CLI usability contracts; all inputs are synthetic and all checks are offline."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CLIExperienceTests(unittest.TestCase):
    def run_cli(self, *arguments, script=None):
        command = [sys.executable, "-c", script] if script else [sys.executable, "-m", "a2ac"]
        return subprocess.run(
            [*command, *map(str, arguments)],
            cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )

    def test_help_teaches_check_and_first_account_workflow_in_chinese(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("示例", result.stdout)
        self.assertIn("--check", result.stdout)
        self.assertIn("--limit 1", result.stdout)
        self.assertIn("--json", result.stdout)

    def test_ui_help_is_available_without_an_account_file(self):
        result = self.run_cli("ui", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--port", result.stdout)
        self.assertIn("--no-open", result.stdout)

    def test_retry_and_proxy_options_are_available_without_exposing_proxy_passwords(self):
        help_result = self.run_cli("--help")
        self.assertIn("--retries", help_result.stdout)
        self.assertIn("--proxy", help_result.stdout)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----example-pass----\n", encoding="utf-8")
            result = self.run_cli(source, "--check", "--proxy", "socks5://localhost:1080")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid_proxy", result.stderr)

    def test_invalid_proxy_is_sanitized_in_json_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----private-password----\n", encoding="utf-8")
            result = self.run_cli(source, "--check", "--json", "--proxy", "http://private-user:private-secret@localhost:8080")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stdout.startswith("{"), result.stderr)
        self.assertEqual(json.loads(result.stdout), {"event": "error", "error": "invalid_proxy"})
        self.assertEqual(result.stderr, "")
        self.assertNotIn("private-secret", result.stdout)

    def test_cli_retry_budget_reaches_runner_and_proxy_credentials_stay_private(self):
        # Replace only the external browser boundary; exercise the real CLI and runner.
        script = (
            "import os, sys\nfrom a2ac import cli, runner\nfrom a2ac.core import ConversionError\n"
            "os.environ['A2AC_PROXY_USERNAME'] = 'private-user'\n"
            "os.environ['A2AC_PROXY_PASSWORD'] = 'private-secret'\n"
            "class Browser:\n    def close(self): pass\n"
            "cli._launch = lambda *args: Browser()\n"
            "def offline_login(browser, account, session, **kwargs):\n"
            "    proxy = kwargs.get('proxy')\n"
            "    if proxy is None or proxy.username != 'private-user' or proxy.password != 'private-secret':\n"
            "        raise ConversionError('proxy_not_applied')\n"
            "    raise ConversionError('browser_navigation_error', retryable=True)\n"
            "runner.login = offline_login\nraise SystemExit(cli.main(sys.argv[1:]))\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----private-password----\n", encoding="utf-8")
            result = self.run_cli(source, "--json", "--out", Path(directory) / "exports", "--retries", "2",
                                  "--proxy", "http://localhost:8080", script=script)
        self.assertEqual(result.returncode, 1, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        retries = [item for item in events if item.get("status") == "retrying"]
        self.assertEqual([item["attempt"] for item in retries], [2, 3])
        self.assertEqual(events[-2]["attempts"], 3)
        self.assertEqual(events[-1]["failed"], 1)
        self.assertEqual(result.stderr, "")
        for secret in ("private-user", "private-secret", "private-password", "owner@example.invalid"):
            self.assertNotIn(secret, result.stdout)

    def test_completed_report_survives_browser_cleanup_failure(self):
        from a2ac.storage import account_path
        script = (
            "import sys\nfrom a2ac import cli\n"
            "class Browser:\n    def close(self): raise RuntimeError('synthetic-private-cleanup-detail')\n"
            "cli._launch = lambda *args: Browser()\nraise SystemExit(cli.main(sys.argv[1:]))\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "accounts.txt"
            source.write_text("owner@example.invalid----synthetic-password----\n", encoding="utf-8")
            account_path(root, "owner@example.invalid").write_text(json.dumps({
                "type": "openai", "email": "owner@example.invalid", "access_token": "synthetic-at",
                "refresh_token": "synthetic-rt", "id_token": "synthetic-id",
            }), encoding="utf-8")
            result = self.run_cli(source, "--out", root, "--json", script=script)
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(events[-1]["event"], "summary", result.stdout)
            self.assertEqual(events[-1]["skipped"], 1)
            report = json.loads(Path(events[-1]["report"]).read_text(encoding="utf-8"))
            self.assertEqual(report["skipped"], 1)
            self.assertIn("browser_cleanup_failed", json.dumps(report))
            self.assertNotIn("synthetic-private-cleanup-detail", result.stdout + result.stderr)

    def test_version_does_not_require_an_account_file(self):
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.strip(), r"^a2ac \d+\.\d+\.\d+$")

    def test_input_error_offers_recovery_without_echoing_input_or_traceback(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_cli(Path(directory) / "private-account-name.txt", "--check")
        self.assertEqual(result.returncode, 2)
        self.assertIn("input_unreadable", result.stderr)
        self.assertIn("UTF-8", result.stderr)
        for secret in ("private-account-name", "Traceback"):
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_output_file_is_rejected_before_any_browser_can_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----private-password----\n", encoding="utf-8")
            destination = Path(directory) / "not-a-directory"
            destination.write_text("keep me", encoding="utf-8")
            # Prevent a real provider request even while preflight is still missing.
            script = (
                "import sys\nfrom a2ac import cli\nfrom a2ac.core import ConversionError\n"
                "def refuse_browser(*args):\n    raise ConversionError('browser_started_before_output_check')\n"
                "cli._launch = refuse_browser\nraise SystemExit(cli.main(sys.argv[1:]))\n"
            )
            result = self.run_cli(source, "--out", destination, script=script)
            self.assertEqual(destination.read_text(), "keep me")
        self.assertEqual(result.returncode, 2)
        self.assertIn("output_unwritable", result.stderr)
        self.assertIn("--out", result.stderr)
        self.assertNotIn("private-password", result.stdout + result.stderr)

    def test_json_check_produces_a_parseable_event_without_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----private-password----\n", encoding="utf-8")
            output = Path(directory) / "unused"
            result = self.run_cli(source, "--check", "--json", "--out", output)
            self.assertFalse(output.exists())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"event": "check", "valid": True, "accounts": 1})
        self.assertEqual(result.stderr, "")

    def test_json_failure_keeps_code_and_source_line_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("\nprivate-invalid-record\n", encoding="utf-8")
            result = self.run_cli(source, "--check", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stdout.startswith("{"), result.stderr)
        self.assertEqual(json.loads(result.stdout), {"event": "error", "error": "invalid_record", "line": 2})
        self.assertEqual(result.stderr, "")
        self.assertNotIn("private-invalid-record", result.stdout)


if __name__ == "__main__":
    unittest.main()
