"""Serial conversion with safe pre-auth retries, cooperative stop and private reports."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Callable

from .browser import login
from .core import Account, ConversionError
from .oauth import OAuthConfig, OAuthSession, build_record
from .runtime import ProxyConfig
from .storage import account_path, write_json
from .transport import exchange_tokens


_RETRYABLE = {"browser_navigation_error", "login_timeout"}


def _existing_export(path: Path, account: Account) -> bool:
    if path.is_symlink():
        raise ConversionError("unsafe_output_path")
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ConversionError("invalid_existing_export")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise ConversionError("invalid_existing_export") from None
    if not isinstance(data, dict) or data.get("type") != "openai" or str(data.get("email", "")).casefold() != account.email.casefold():
        raise ConversionError("invalid_existing_export")
    if not all(isinstance(data.get(key), str) and data[key].strip() for key in ("access_token", "refresh_token", "id_token")):
        raise ConversionError("invalid_existing_export")
    return True


def convert_accounts(
    accounts: list[Account], output: Path, browser, config: OAuthConfig | None = None, *,
    timeout: float = 120, overwrite: bool = False, progress: Callable[[dict], None] | None = None,
    retries: int = 0, retry_delay: float = 2, proxy: ProxyConfig | None = None,
    cancel: threading.Event | None = None,
) -> dict:
    if type(retries) is not int or not 0 <= retries <= 3 or retry_delay < 0 or retry_delay > 30:
        raise ConversionError("invalid_options")
    config = config or OAuthConfig()
    cancel = cancel or threading.Event()
    report = {"total": len(accounts), "success": 0, "failed": 0, "skipped": 0, "cancelled": 0, "results": []}

    def emit(event: dict) -> None:
        if progress:
            progress(dict(event))

    def finish(result: dict) -> None:
        report["results"].append(result)
        report[result["status"]] += 1
        emit(result)

    for index, account in enumerate(accounts, 1):
        result = {"index": index, "line": account.line, "status": "failed"}
        if cancel.is_set():
            finish({**result, "status": "cancelled"})
            continue
        emit({**result, "status": "processing", "attempt": 1})
        try:
            target = account_path(output, account.email)
            if target.exists() and not overwrite:
                _existing_export(target, account)
                result["status"] = "skipped"
            else:
                for attempt in range(1, retries + 2):
                    if cancel.is_set():
                        raise ConversionError("cancelled")
                    result["attempts"] = attempt
                    session = OAuthSession.create(config, account.email)
                    try:
                        callback = login(browser, account, session, timeout=timeout, proxy=proxy, cancel=cancel)
                        if cancel.is_set():
                            raise ConversionError("cancelled")
                        # An authorization code is never retried, even after a network error.
                        tokens = exchange_tokens(config, session.exchange_payload(callback), timeout=min(timeout, 30), proxy=proxy)
                        record = build_record(account, tokens, session)
                        if cancel.is_set():
                            raise ConversionError("cancelled")
                        write_json(target, record, overwrite=overwrite)
                        result.update(status="success", file=target.name)
                        break
                    except ConversionError as exc:
                        if not (exc.retryable and exc.code in _RETRYABLE and attempt <= retries):
                            raise
                        delay = min(retry_delay * 2 ** (attempt - 1), 30)
                        emit({"index": index, "line": account.line, "status": "retrying",
                              "attempt": attempt + 1, "delay": delay, "error": exc.code})
                        if cancel.wait(delay):
                            raise ConversionError("cancelled") from None
                        emit({"index": index, "line": account.line, "status": "processing", "attempt": attempt + 1})
        except ConversionError as exc:
            if exc.code == "cancelled":
                result["status"] = "cancelled"
            else:
                result["error"] = exc.code
        except Exception:
            # Library exceptions may contain credentials, OAuth codes or request bodies.
            result["error"] = "unexpected_error"
        finish(result)
        if result.get("error") in ("rate_limited", "token_http_429"):
            for remaining in range(index + 1, len(accounts) + 1):
                finish({"index": remaining, "line": accounts[remaining - 1].line,
                        "status": "failed", "error": "stopped_after_rate_limit"})
            break
    return report
