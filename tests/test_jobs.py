"""Worker failure recovery with real report files and synthetic existing exports."""
import builtins
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from a2ac.core import parse_accounts
from a2ac.jobs import JobManager
from a2ac.storage import account_path


class BrowserBoundary:
    def __init__(self, fail_close=False):
        self.fail_close = fail_close

    def close(self):
        if self.fail_close:
            raise RuntimeError("synthetic-private-cleanup-detail")


class JobFailureTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name)
        self.source = "owner@example.invalid----synthetic-password----\n"
        account_path(self.output, "owner@example.invalid").write_text(json.dumps({
            "type": "openai", "email": "owner@example.invalid", "access_token": "synthetic-at",
            "refresh_token": "synthetic-rt", "id_token": "synthetic-id",
        }), encoding="utf-8")
        self.manager = JobManager()
        self.addCleanup(self.manager.close)
        self.options = {"output": str(self.output), "headless": True}

    def test_failed_thread_start_releases_busy_state_and_allows_next_job(self):
        with patch("a2ac.jobs.threading.Thread.start", side_effect=RuntimeError("synthetic-start-failure")):
            with self.assertRaises(Exception):
                self.manager.start(self.source, self.options)
        self.assertIsNone(self.manager.state()["active_job"])
        self.assertIsNone(self.manager.worker)
        self.assertTrue(all(row["status"] == "failed" for row in self.manager.state()["jobs"]))
        with patch("a2ac.jobs._launch", return_value=BrowserBoundary()):
            job = self.manager.start(self.source, self.options)
            self.manager.worker.join(timeout=10)
        self.assertEqual(self.manager.report(job["id"])["skipped"], 1)

    def test_worker_import_failure_finalizes_job_and_clears_accounts(self):
        original_import = builtins.__import__
        accounts = parse_accounts(self.source)

        def fail_dependency(name, *args, **kwargs):
            if name == "playwright.sync_api":
                raise ImportError("synthetic-private-import-detail")
            return original_import(name, *args, **kwargs)

        with patch("a2ac.jobs.validate_text", return_value=accounts), patch("builtins.__import__", fail_dependency):
            self.manager.start(self.source, self.options)
            self.manager.worker.join(timeout=10)
        snapshot = self.manager.state()
        self.assertIsNone(snapshot["active_job"])
        self.assertEqual(snapshot["jobs"][0]["status"], "failed")
        self.assertEqual(accounts, [])
        self.assertNotIn("synthetic-private-import-detail", json.dumps(snapshot))

    def test_completed_report_survives_browser_cleanup_failure(self):
        with patch("a2ac.jobs._launch", return_value=BrowserBoundary(fail_close=True)):
            job = self.manager.start(self.source, self.options)
            self.manager.worker.join(timeout=10)
        snapshot = self.manager.state()["jobs"][0]
        self.assertTrue(snapshot["report_available"])
        self.assertEqual(snapshot["status"], "completed")
        report = self.manager.report(job["id"])
        self.assertEqual(report["skipped"], 1)
        reports = list(self.output.glob("report-*.json"))
        self.assertEqual(len(reports), 1)
        self.assertEqual(json.loads(reports[0].read_text(encoding="utf-8"))["skipped"], 1)
        self.assertIn("browser_cleanup_failed", json.dumps(report))
        self.assertNotIn("synthetic-private-cleanup-detail", json.dumps(report) + json.dumps(snapshot))


if __name__ == "__main__":
    unittest.main()
