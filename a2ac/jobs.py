"""A single local browser worker; job snapshots never include input or proxy secrets."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import secrets
import threading

from . import __version__
from .cli import _launch
from .core import ConversionError, parse_accounts
from .oauth import OAuthConfig
from .runtime import RunOptions
from .storage import prepare_output, write_json


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def validate_text(text: str) -> list:
    if not isinstance(text, str):
        raise ConversionError("invalid_request")
    if len(text.encode("utf-8")) > 10 * 1024 * 1024:
        raise ConversionError("input_too_large")
    accounts = parse_accounts(text)
    if len(accounts) > 1000:
        raise ConversionError("too_many_accounts")
    return accounts


class JobManager:
    def __init__(self, config: OAuthConfig | None = None):
        self.config = config or OAuthConfig()
        self.lock = threading.RLock()
        self.jobs: OrderedDict[str, dict] = OrderedDict()
        self.active: str | None = None
        self.worker: threading.Thread | None = None
        self.stops: dict[str, threading.Event] = {}
        self.reports: dict[str, dict] = {}

    def state(self) -> dict:
        import copy
        with self.lock:
            return {"version": __version__, "active_job": self.active,
                    "jobs": copy.deepcopy(list(reversed(self.jobs.values())))}

    def start(self, text: str, values: dict) -> dict:
        accounts = validate_text(text)
        options = RunOptions.from_dict(values)
        if importlib.util.find_spec("playwright") is None:
            raise ConversionError("playwright_not_installed")
        if options.limit:
            accounts = accounts[:options.limit]
        with self.lock:
            if self.active is not None:
                raise ConversionError("job_busy")
            # No browser or network is used by preflight.
            prepare_output(options.output)
            job_id = secrets.token_hex(12)
            job = {"id": job_id, "status": "queued", "total": len(accounts),
                   "counts": {"success": 0, "failed": 0, "skipped": 0, "cancelled": 0},
                   "results": [], "events": [], "options": options.public(),
                   "started_at": _now(), "finished_at": None, "report_available": False}
            self.jobs[job_id] = job
            self.active = job_id
            stop = threading.Event()
            self.stops[job_id] = stop
            while len(self.jobs) > 12:
                oldest, _ = self.jobs.popitem(last=False)
                self.stops.pop(oldest, None)
                self.reports.pop(oldest, None)
            try:
                self.worker = threading.Thread(target=self._work, args=(job_id, accounts, options, stop), daemon=True)
                self.worker.start()
            except Exception:
                accounts.clear()
                self.worker = None
                self.active = None
                self.stops.pop(job_id, None)
                job.update(status="failed", error="unexpected_error", finished_at=_now())
                raise ConversionError("unexpected_error") from None
            return dict(job)

    def stop(self, job_id: str) -> dict:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise ConversionError("job_not_found")
            if job["status"] in ("queued", "running", "stopping"):
                self.stops[job_id].set()
                job["status"] = "stopping"
            import copy
            return copy.deepcopy(job)

    def report(self, job_id: str) -> dict:
        import copy
        with self.lock:
            if job_id not in self.jobs:
                raise ConversionError("job_not_found")
            if job_id not in self.reports:
                raise ConversionError("report_unavailable")
            return copy.deepcopy(self.reports[job_id])

    def close(self) -> None:
        with self.lock:
            for stop in self.stops.values():
                stop.set()
        if self.worker:
            self.worker.join(timeout=5)

    def _work(self, job_id, accounts, options, stop) -> None:
        job = self.jobs[job_id]

        def progress(event: dict) -> None:
            with self.lock:
                item = {**event, "seq": (job["events"][-1]["seq"] + 1 if job["events"] else 1)}
                job["events"].append(item)
                # Bound polling payload and memory without losing final result rows.
                del job["events"][:-200]
                if event["status"] in job["counts"]:
                    job["results"].append(dict(event))
                    job["counts"][event["status"]] += 1

        try:
            from playwright.sync_api import sync_playwright
            from .runner import convert_accounts
            with self.lock:
                if not stop.is_set():
                    job["status"] = "running"
            if stop.is_set():
                browser = None
                report = convert_accounts(accounts, options.output, browser, self.config, cancel=stop, progress=progress)
            else:
                report = None
                try:
                    with sync_playwright() as playwright:
                        browser = _launch(playwright, options.browser, options.headless)
                        try:
                            report = convert_accounts(accounts, options.output, browser, self.config, timeout=options.timeout,
                                                      overwrite=options.overwrite, retries=options.retries,
                                                      proxy=options.proxy, cancel=stop, progress=progress)
                        finally:
                            browser.close()
                except Exception:
                    if report is None:
                        raise
                    # Completed results survive browser/driver cleanup errors.
                    report.setdefault("warnings", []).append("browser_cleanup_failed")
            with self.lock:
                self.reports[job_id] = report
                job["report_available"] = True
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            write_json(options.output / f"report-{stamp}-{job_id[:8]}.json", report)
            with self.lock:
                job["status"] = "cancelled" if report["cancelled"] else "completed"
        except ConversionError as exc:
            with self.lock:
                job.update(status="failed", error=exc.code)
        except Exception:
            with self.lock:
                job.update(status="failed", error="unexpected_error")
        finally:
            accounts.clear()
            with self.lock:
                job["finished_at"] = _now()
                self.active = None
                self.stops.pop(job_id, None)
