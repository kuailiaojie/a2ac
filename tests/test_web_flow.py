"""Real WebUI, HTTP API, worker and browser against a loopback OAuth fixture only."""
import json
from pathlib import Path
import tempfile
import threading
import unittest

from a2ac.jobs import JobManager
from a2ac.webui import create_server
from tests import test_browser_flow as fixture_module


class WebFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.fixture = fixture_module.BrowserFlowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.manager = JobManager(config=self.fixture.config)
        self.server = create_server(port=0, manager=self.manager)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.source = f"{self.fixture.account.email}----{self.fixture.account.password}----{self.fixture.account.totp_secret}\n"

    def open_authenticated(self):
        self.page.goto(self.base + "/#token=" + self.server.token)
        self.page.wait_for_function("() =>!document.querySelector('#start-job').disabled")
        self.configure_test_options()

    def configure_test_options(self):
        self.page.locator("#browser").select_option("chrome")
        self.page.locator("#headless").check()
        self.page.locator("#output").fill(self.directory.name)

    def input_and_start(self):
        self.page.locator("#paste-details > summary").click()
        self.page.locator("#source-text").fill(self.source)
        self.page.locator("#start-job").click()

    def test_missing_token_never_polls_api_or_enables_submission(self):
        requests = []
        self.page.on("request", lambda request: requests.append(request.url))
        self.page.goto(self.base)
        self.page.wait_for_function("() =>document.querySelector('#connection-state').dataset.state === 'unauthenticated'")
        self.assertTrue(self.page.locator("#start-job").is_disabled())
        self.assertFalse(any("/api/" in url for url in requests))
        self.assertEqual(self.errors, [])

    def test_validate_run_download_filter_and_refresh_use_actual_job_state(self):
        self.open_authenticated()
        self.page.locator("#source-file").set_input_files({"name": "synthetic.txt", "mimeType": "text/plain", "buffer": self.source.encode()})
        self.page.wait_for_function("() =>!document.querySelector('#task-fields').disabled")
        self.page.locator("#validate-input").click()
        self.page.wait_for_function("() =>!document.querySelector('#validated-preview').hidden")
        self.assertEqual(len(self.manager.state()["jobs"]), 0)
        self.page.locator("#start-job").click()
        self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'completed'", timeout=30000)
        self.assertEqual(self.page.locator("#source-text").input_value(), "")
        self.assertEqual(self.page.locator("#source-file").input_value(), "")
        self.assertEqual(self.page.locator("#progress-ratio").inner_text(), "1 / 1")
        self.assertEqual(len(list(Path(self.directory.name).glob("openai-*.json"))), 1)
        self.page.locator("#result-filter").select_option("failed")
        self.assertEqual(self.page.locator("#results-list li").count(), 0)
        self.page.locator("#result-filter").select_option("success")
        self.assertEqual(self.page.locator("#results-list li").count(), 1)
        with self.page.expect_download() as pending:
            self.page.locator("#download-report").click()
        report = json.loads(pending.value.path().read_text())
        self.assertEqual(report["success"], 1)
        rendered = self.page.locator("body").inner_text() + json.dumps(report) + json.dumps(self.manager.state())
        storage = self.page.evaluate("JSON.stringify({local: {...localStorage}, session: {...sessionStorage}})")
        for secret in (self.fixture.account.email, self.fixture.account.password, self.fixture.account.totp_secret):
            self.assertNotIn(secret, rendered + storage)
        self.assertNotIn("#token", self.page.url)
        self.page.reload()
        self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'completed'")
        self.assertEqual(self.page.locator("#history-list li").count(), 1)
        import os
        if os.environ.get("A2AC_DOC_SCREENSHOTS"):
            evidence = Path(os.environ["A2AC_DOC_SCREENSHOTS"])
            evidence.mkdir(parents=True, exist_ok=True)
            self.page.set_viewport_size({"width": 1440, "height": 1040})
            for theme in ("light", "dark"):
                self.page.locator("#theme").select_option(theme)
                self.page.wait_for_function("() => document.getAnimations().every(animation => animation.playState !== 'running')")
                self.page.screenshot(path=str(evidence / f"workbench-{theme}.png"))
            self.page.set_viewport_size({"width": 390, "height": 844})
            self.page.locator("#theme").select_option("light")
            self.page.wait_for_function("() => document.getAnimations().every(animation => animation.playState !== 'running')")
            self.page.screenshot(path=str(evidence / "workbench-mobile.png"), full_page=True)
        self.assertEqual(self.errors, [])

    def test_importing_a_file_preserves_proxy_settings_until_submission(self):
        from playwright.sync_api import expect
        self.open_authenticated()
        self.page.locator("#proxy-details > summary").click()
        self.page.locator("#proxy-enabled").check()
        self.page.locator("#proxy-server").fill("http://127.0.0.1:1")
        self.page.locator("#proxy-username").fill("synthetic-user")
        self.page.locator("#proxy-password").fill("synthetic-proxy-password")
        try:
            self.page.locator("#source-file").set_input_files({"name": "synthetic.txt", "mimeType": "text/plain", "buffer": self.source.encode()})
            self.page.wait_for_function("() =>!document.querySelector('#task-fields').disabled")
            expect(self.page.locator("#proxy-password")).to_have_value("synthetic-proxy-password")
            # Disable this intentionally unreachable proxy before the real loopback job.
            self.page.locator("#proxy-enabled").uncheck()
            self.page.locator("#start-job").click()
            self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'completed'", timeout=30000)
            expect(self.page.locator("#proxy-password")).to_have_value("")
        finally:
            import os
            if os.environ.get("A2AC_EVIDENCE_DIR"):
                self.page.screenshot(path=str(Path(os.environ["A2AC_EVIDENCE_DIR"]) / "proxy-import.png"), full_page=True)

    def test_stop_in_progress_cancels_remaining_without_exports(self):
        # The real fixture's /health intentionally has no form, leaving the worker waiting.
        from dataclasses import replace
        self.manager.config = replace(self.fixture.config, authorize_endpoint=self.fixture.config.issuer + "/health")
        self.open_authenticated()
        self.input_and_start()
        self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'running'")
        self.page.locator("#stop-job").click()
        try:
            self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'cancelled'", timeout=15000)
        except Exception:
            self.fail(json.dumps({"server": self.manager.state(), "ui_status": self.page.locator("#job-status").inner_text(),
                                  "ui_detail": self.page.locator("#report-feedback").inner_text(), "errors": self.errors}))
        report = self.manager.report(self.manager.state()["jobs"][0]["id"])
        self.assertEqual(report["cancelled"], 1)
        self.assertEqual(list(Path(self.directory.name).glob("openai-*.json")), [])
        self.assertEqual(self.fixture.steps, [])
        self.assertEqual(self.errors, [])

    def test_expired_history_disappears_after_server_prunes_it(self):
        self.open_authenticated()
        self.input_and_start()
        self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'completed'", timeout=30000)
        with self.manager.lock:
            self.manager.jobs.clear()
            self.manager.reports.clear()
        self.page.reload()
        self.page.wait_for_function("() =>!document.querySelector('#task-fields').disabled")
        self.assertEqual(self.page.locator("#history-list li").count(), 0)
        # Reload intentionally restores product defaults, not prior private options.
        # Reapply the fixture's headless browser and temporary output directory.
        self.configure_test_options()
        # The real in-page poll must also remove evicted entries without a reload.
        self.assertTrue(self.page.locator("#headless").is_checked(), "The second CI job requires headless mode after reload")
        self.assertEqual(self.page.locator("#output").input_value(), self.directory.name)
        self.input_and_start()
        self.page.wait_for_function("() =>document.querySelector('#job-status').dataset.status === 'completed'", timeout=30000)
        with self.manager.lock:
            self.manager.jobs.clear()
            self.manager.reports.clear()
        from playwright.sync_api import expect
        try:
            expect(self.page.locator("#history-list li")).to_have_count(0, timeout=6000)
        finally:
            import os
            if os.environ.get("A2AC_EVIDENCE_DIR"):
                self.page.screenshot(path=str(Path(os.environ["A2AC_EVIDENCE_DIR"]) / "history-sync.png"), full_page=True)
        self.assertTrue(self.page.locator("#activity-empty").is_visible())
        self.assertEqual(self.errors, [])

    def test_diagnostics_and_responsive_theme_controls(self):
        self.open_authenticated()
        self.page.locator("#run-diagnostics").click()
        self.page.wait_for_function("() =>!document.querySelector('#diagnostics-content').hidden")
        self.assertIn("Python", self.page.locator("#diagnostics-values").inner_text())
        for width, theme in ((1440, "light"), (390, "light"), (390, "dark")):
            self.page.set_viewport_size({"width": width, "height": 900})
            self.page.locator("#theme").select_option(theme)
            self.assertEqual(self.page.evaluate("document.documentElement.dataset.theme"), theme)
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
