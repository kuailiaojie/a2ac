"""Console entry point; never print exception details from browser/network libraries."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import sys

from . import __version__
from .core import ConversionError, read_accounts
from .oauth import OAuthConfig
from .storage import prepare_output, write_json
from .runtime import ProxyConfig

_HINTS = {
    "invalid_proxy": "请填写 http://主机:端口；代理用户名/密码单独设置，不支持 SOCKS、路径或内嵌凭据。",
    "invalid_options": "请检查参数类型与范围：超时 10–600 秒、额外重试 0–3 次。",
    "invalid_request": "请求格式无效，请刷新本地页面后重试。",
    "too_many_accounts": "WebUI 每批最多 1000 个账号，请拆分文件后运行。",
    "unauthorized": "本地会话无效，请从终端重新打开包含会话标识的控制台链接。",
    "forbidden_origin": "仅允许从本机控制台发起请求。",
    "job_busy": "已有任务正在运行或停止，请等待其结束。",
    "job_not_found": "任务已不存在；历史只保留在当前服务内存中。",
    "report_unavailable": "任务报告尚未生成，请等待任务结束。",
    "cancelled": "任务已取消，已完成导出保留。",
    "input_unreadable": "请确认输入文件存在、可读取，并使用 UTF-8 编码。",
    "input_too_large": "输入文件不能超过 10 MiB，请拆分后再试。",
    "empty_input": "输入文件为空，请每行填写一个账号。",
    "invalid_record": "每行格式应为 邮箱、密码、2FA 密钥三段（用四个连字符分隔）；无 2FA 时保留末尾分隔符。",
    "invalid_email": "请检查该行邮箱格式。",
    "invalid_password": "密码不能为空，也不能包含换行或控制字符。",
    "invalid_totp_secret": "请填写验证器的 Base32 密钥，而不是当前的六位验证码。",
    "duplicate_account": "同一邮箱只能出现一次，大小写不区分。",
    "output_unwritable": "请用 --out 选择可写目录（不是文件），且文件系统需支持硬链接。",
    "unsafe_output_path": "输出路径不能使用符号链接，请用 --out 选择真实目录。",
    "output_write_failed": "保存失败，请检查输出目录权限、磁盘空间和硬链接支持。",
    "output_exists": "目标已存在；默认不会覆盖，如需重新授权请使用 --overwrite。",
    "invalid_existing_export": "已有导出不完整或不属于该账号；请移走后重试，或使用 --overwrite。",
    "playwright_not_installed": "请先运行 python -m pip install -r requirements.txt 安装依赖。",
    "browser_unavailable": "请安装 Chrome / Edge，或运行 python -m playwright install chromium。",
    "browser_closed": "浏览器被关闭；已完成导出保留，重新运行可继续处理。",
    "browser_navigation_error": "浏览器导航失败，请检查网络连接后重试。",
    "login_timeout": "登录超时，请检查网络；可用 --timeout 适当延长等待。",
    "login_rejected": "登录被拒绝，请核对该行凭据；本次不会自动重试。",
    "totp_secret_required": "该账号需要验证器密钥，请补全该行第三段。",
    "challenge_required": "服务要求人机验证，本工具不会绕过或自动重试。请停止并自行检查账号。",
    "extra_verification_required": "服务要求邮件或短信等额外验证，本工具不会代取验证码。",
    "rate_limited": "服务限流，本批次已停止。请等待服务允许后再手动运行。",
    "stopped_after_rate_limit": "前面的账号触发限流，该账号未发起登录。",
    "token_network_error": "令牌请求失败，请检查网络连接；不会自动重用授权码。",
    "interrupted": "已中断；已完成导出保留，重新运行会跳过完整的已有文件。",
}
_STATUS = {"processing": "处理中", "retrying": "等待安全重试", "success": "成功", "failed": "失败", "skipped": "跳过已有导出", "cancelled": "已取消"}


def _hint(code: str) -> str:
    if code.startswith("token_http_"):
        return "授权服务拒绝令牌请求；请检查账号状态，勿反复重试。"
    return _HINTS.get(code, "请检查账号、网络和运行环境；诊断时仅分享错误码，不要分享凭据或令牌。")


def _json_event(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, ensure_ascii=True), flush=True)


def _error(code: str, line: int | None, json_mode: bool) -> None:
    if json_mode:
        fields = {"error": code}
        if line is not None:
            fields["line"] = line
        _json_event("error", **fields)
    else:
        location = f"（第 {line} 行）" if line is not None else ""
        print(f"错误 {code}{location}：{_hint(code)}", file=sys.stderr, flush=True)


def _launch(playwright, choice: str, headless: bool):
    from playwright.sync_api import Error as BrowserError
    channels = ("chrome", "msedge", None) if choice == "auto" else (None if choice == "chromium" else choice,)
    for channel in channels:
        try:
            return playwright.chromium.launch(channel=channel, headless=headless, timeout=15000)
        except BrowserError:
            continue
    raise ConversionError("browser_unavailable")


def _timeout(value: str) -> int:
    try:
        number = int(value)
        if 10 <= number <= 600:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("timeout must be 10..600 seconds（单位：秒）")


def _retries(value: str) -> int:
    try:
        number = int(value)
        if 0 <= number <= 3:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("retries must be 0..3（仅提交凭据前的临时网络失败）")


def _positive(value: str) -> int:
    try:
        number = int(value)
        if number >= 1:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("limit must be a positive integer（至少为 1）")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "ui":
        from .webui import main as ui_main
        return ui_main(argv[1:])
    parser = argparse.ArgumentParser(
        prog="a2ac", description="将你拥有或获授权管理的账号 TXT 导出为本地 OpenAI OAuth JSON。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例（也可使用安装后的 a2ac 命令）：
  python -m a2ac accounts.txt --check                 仅本地校验，不联网
  python -m a2ac accounts.txt --limit 1               先处理一个账号
  python -m a2ac accounts.txt --out ./output          正常运行，默认跳过已有导出
  python -m a2ac accounts.txt --json                  输出 JSON Lines，便于脚本处理
  python -m a2ac ui                                  打开本机 WebUI
  python -m a2ac accounts.txt --retries 1              仅重试提交凭据前的临时网络失败

输入：每行 邮箱、密码、2FA 密钥三段（用四个连字符分隔）；无 2FA 时保留末尾的 ----。
代理认证：通过 A2AC_PROXY_USERNAME / A2AC_PROXY_PASSWORD 环境变量提供，不要嵌入 URL。
安全：不打印凭据，不绕过人机验证，不重试认证失败或限流；Ctrl+C 中断后可重新运行。
""",
    )
    parser.add_argument("--version", action="version", version=f"a2ac {__version__}")
    parser.add_argument("accounts", type=Path, help="UTF-8 账号文件")
    parser.add_argument("--check", action="store_true", help="仅本地校验输入，不启动浏览器、不联网")
    parser.add_argument("--out", type=Path, default=Path("output"), help="JSON 输出目录（默认：output）")
    parser.add_argument("--browser", choices=("auto", "chrome", "msedge", "chromium"), default="auto",
                        help="浏览器（默认 auto：依次尝试 Chrome、Edge、Chromium）")
    parser.add_argument("--headless", action="store_true", help="隐藏浏览器窗口（默认显示）")
    parser.add_argument("--timeout", type=_timeout, default=120, help="每个账号的登录等待时间，10..600 秒（默认：120）")
    parser.add_argument("--overwrite", action="store_true", help="重新授权并覆盖已有导出（默认跳过完整的已有文件）")
    parser.add_argument("--limit", type=_positive, help="仅处理前 N 个账号，建议先用 --limit 1")
    parser.add_argument("--json", action="store_true", help="运行事件输出为 JSON Lines，不混入中文提示")
    parser.add_argument("--retries", type=_retries, default=0,
                        help="提交凭据前临时网络失败的额外重试次数，0..3（CLI 默认：0）")
    parser.add_argument("--proxy", metavar="URL", help="固定 HTTP 代理，例如 http://127.0.0.1:7890；认证使用环境变量")
    args = parser.parse_args(argv)
    try:
        proxy = ProxyConfig.parse(args.proxy, os.environ.get("A2AC_PROXY_USERNAME", ""),
                                  os.environ.get("A2AC_PROXY_PASSWORD", "")) if args.proxy is not None else None
        accounts = read_accounts(args.accounts)
        if args.check:
            if args.json:
                _json_event("check", valid=True, accounts=len(accounts))
            else:
                # Preserve the original --check stdout contract for existing scripts.
                print(json.dumps({"valid": True, "accounts": len(accounts)}))
            return 0
        if args.limit is not None:
            accounts = accounts[:args.limit]
        prepare_output(args.out)
        output = args.out.resolve()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise ConversionError("playwright_not_installed") from None
        from .runner import convert_accounts

        if args.json:
            _json_event("start", total=len(accounts), output=str(output))
        else:
            print(f"准备处理 {len(accounts)} 个账号；输出目录：{output}", flush=True)
            print("已有完整导出将跳过。可按 Ctrl+C 中断；日志不会显示账号或令牌。", flush=True)

        def progress(result: dict) -> None:
            if args.json:
                _json_event("progress", **result)
                return
            message = f"[{result['index']}/{len(accounts)}] 第 {result['line']} 行：{_STATUS[result['status']]}"
            if "error" in result:
                message += f" [{result['error']}] {_hint(result['error'])}"
            print(message, flush=True)

        report = None
        try:
            with sync_playwright() as playwright:
                browser = _launch(playwright, args.browser, args.headless)
                try:
                    report = convert_accounts(accounts, output, browser, OAuthConfig(), timeout=args.timeout,
                                              overwrite=args.overwrite, progress=progress,
                                              retries=args.retries, proxy=proxy)
                finally:
                    browser.close()
        except Exception:
            if report is None:
                raise
            report.setdefault("warnings", []).append("browser_cleanup_failed")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"report-{stamp}-{secrets.token_hex(4)}.json"
        report_path = output / name
        write_json(report_path, report)
        counts = {key: report[key] for key in ("total", "success", "failed", "skipped")}
        if args.json:
            warnings = {"warnings": report["warnings"]} if report.get("warnings") else {}
            _json_event("summary", **counts, report=str(report_path), **warnings)
        else:
            print(f"完成：总计 {counts['total']}，成功 {counts['success']}，失败 {counts['failed']}，跳过 {counts['skipped']}。")
            print(f"报告：{report_path}")
            if report.get("warnings"):
                print("警告 [browser_cleanup_failed]：结果已保存，但浏览器清理未正常完成，请检查残留窗口。")
        return 1 if report["failed"] else 0
    except ConversionError as exc:
        _error(exc.code, exc.line, args.json)
        return 2
    except KeyboardInterrupt:
        _error("interrupted", None, args.json)
        return 130
    except Exception:
        _error("unexpected_error", None, args.json)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
