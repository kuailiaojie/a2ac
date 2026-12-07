"""Input failures must be rejected before opening a browser or printing secrets."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InputCLITests(unittest.TestCase):
    def run_check(self, text, *, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text(text, encoding=encoding)
            env = {**os.environ, "PYTHONUTF8": "1"}
            return subprocess.run(
                [sys.executable, "-m", "a2ac", str(source), "--check"],
                cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                timeout=20,
            )

    def test_check_reads_bom_blank_lines_and_plus_addresses_without_exposing_secrets(self):
        result = self.run_check(
            "\nowner+one@example.invalid----private-password----JBSWY3DPEHPK3PXP\n\n"
            "owner.two@example.invalid----another-password----\n", encoding="utf-8-sig",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"valid": True, "accounts": 2})
        for secret in ("private-password", "another-password", "JBSWY3DPEHPK3PXP", "owner+"):
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_invalid_line_is_reported_by_number_not_content(self):
        result = self.run_check("top-secret-email----top-secret-password\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid_record", result.stderr)
        self.assertIn("1", result.stderr)
        self.assertNotIn("top-secret", result.stdout + result.stderr)

    def test_duplicate_email_is_rejected_case_insensitively(self):
        result = self.run_check(
            "Owner@example.invalid----first----\nowner@example.invalid----second----\n"
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate_account", result.stderr)

    def test_invalid_totp_seed_is_rejected_without_echoing_it(self):
        result = self.run_check("owner@example.invalid----password----not-a-base32-seed!\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid_totp_secret", result.stderr)
        self.assertNotIn("not-a-base32", result.stderr)

    def test_password_containing_normal_punctuation_is_not_treated_as_shell_code(self):
        result = self.run_check("owner@example.invalid----$p@ss%#&!^\\\"'----JBSWY3DPEHPK3PXP\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_whitespace_only_file_is_rejected(self):
        result = self.run_check("\n  \n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("empty_input", result.stderr)

    def test_invalid_email_is_rejected(self):
        result = self.run_check("not-an-email----password----\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid_email", result.stderr)

    def test_negative_limit_is_rejected_before_any_login(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "accounts.txt"
            source.write_text("owner@example.invalid----password----\n", encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "a2ac", str(source), "--limit", "0"],
                                    cwd=ROOT, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertIn("positive", result.stderr)

    def test_missing_input_is_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-m", "a2ac", str(Path(directory) / "missing.txt"), "--check"],
                cwd=ROOT, capture_output=True, text=True, timeout=20,
            )
        self.assertEqual(result.returncode, 2)
        self.assertIn("input_unreadable", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
