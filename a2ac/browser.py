"""Visible-browser sign-in for accounts the operator owns or is authorized to manage.

No stealth patches, captcha solver, SMS service, registration, or retry guessing.
Each account gets a fresh in-memory browser context and one submission per step.
"""
from __future__ import annotations

import base64
import re
import time
from urllib.parse import urlsplit

from .core import Account, ConversionError, totp
from .oauth import OAuthSession
from .runtime import ProxyConfig

_SUBMIT = re.compile(r"^(continue|next|verify|submit|log\s?in|sign\s?in|继续|下一步|验证|登录|提交)$", re.I)
_PASSWORD_METHOD = re.compile(r"^(use (a )?password( instead)?|log in with (a )?password|使用密码(登录)?|改用密码)$", re.I)
_CONSENT = re.compile(r"^(allow|authorize|accept|continue|允许|授权|同意|继续)$", re.I)
_PASSIVE_RESOURCES = {"Stylesheet", "Image", "Media", "Font", "Script"}


def _visible(page, selectors: tuple[str, ...]):
    for selector in selectors:
        for element in page.locator(selector).all()[:10]:
            if element.is_visible() and element.is_enabled():
                return element
    return None


def _named(page, role: str, pattern):
    for element in page.get_by_role(role, name=pattern).all()[:10]:
        if element.is_visible() and element.is_enabled():
            return element
    return None


def _trusted_url(url: str, session: OAuthSession) -> bool:
    parsed = urlsplit(url)
    return not (parsed.username or parsed.password) and f"{parsed.scheme}://{parsed.netloc}" in session.config.login_origins


def _assert_origin(page, session: OAuthSession) -> None:
    if not _trusted_url(page.url, session):
        raise ConversionError("unexpected_login_origin")


def _submit(page, field, session: OAuthSession) -> None:
    _assert_origin(page, session)
    button = _named(page, "button", _SUBMIT)
    if button is not None:
        button.click(timeout=3000)
    else:
        field.press("Enter", timeout=3000)


def login(browser, account: Account, session: OAuthSession, *, timeout: float = 120,
          proxy: ProxyConfig | None = None, cancel=None) -> str:
    """Complete existing-account login and intercept the callback before it is consumed."""
    from playwright.sync_api import Error as BrowserError
    options = {"service_workers": "block", "accept_downloads": False}
    if proxy:
        options["proxy"] = proxy.browser_settings()
    context = browser.new_context(**options)
    captured: list[str] = []
    network_error: list[str] = []
    sent_email = sent_password = sent_totp = chose_password = consented = False
    try:
        page = context.new_page()
        # Fetch sees every redirect before transmission, unlike Playwright route().
        cdp = context.new_cdp_session(page)
        callback_prefix = re.compile(r"^" + re.escape(session.config.redirect_uri) + r"(?:\?|$)")

        def capture(event):
            request_id = event["requestId"]
            request = event["request"]
            url = request["url"]
            resource = event.get("resourceType")
            callback = resource == "Document" and callback_prefix.match(url)
            # Static provider assets may use a CDN. Navigation and active requests
            # (forms, fetch/XHR, beacons, etc.) must remain on trusted login origins.
            passive = resource in _PASSIVE_RESOURCES and request["method"] in ("GET", "HEAD")
            if not callback and not passive and not _trusted_url(url, session):
                network_error.append("unexpected_login_origin")
            if network_error:
                cdp.send("Fetch.fulfillRequest", {"requestId": request_id, "responseCode": 403, "body": ""})
            elif callback:
                captured.append(url)
                cdp.send("Fetch.fulfillRequest", {
                    "requestId": request_id, "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "text/plain; charset=utf-8"}],
                    "body": base64.b64encode(b"Authorization captured locally. You may close this window.").decode(),
                })
            else:
                cdp.send("Fetch.continueRequest", {"requestId": request_id})

        def response_received(response):
            if response.status == 429 and _trusted_url(response.url, session):
                network_error.append("rate_limited")

        def check_network():
            if network_error:
                raise ConversionError(network_error[0])

        cdp.on("Fetch.requestPaused", capture)
        cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        context.on("response", response_received)
        page.set_default_timeout(3000)
        deadline = time.monotonic() + timeout
        page.goto(session.authorize_url, wait_until="domcontentloaded", timeout=min(int(timeout * 1000), 30000))
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise ConversionError("cancelled")
            check_network()
            if captured:
                return captured[0]
            if page.is_closed():
                raise ConversionError("browser_closed")
            _assert_origin(page, session)
            text = page.locator("body").inner_text(timeout=3000).lower()
            title = page.title().lower()
            challenge = _visible(page, (
                'iframe[src*="challenges.cloudflare.com"]', 'iframe[src*="recaptcha"]',
                'iframe[src*="hcaptcha"]', '.cf-turnstile',
            ))
            if challenge is not None or any(part in title + " " + text for part in (
                "just a moment", "verify you are human", "verify you're human", "checking your browser",
                "unusual activity", "确认您是真人", "验证您是真人", "人机验证",
            )):
                raise ConversionError("challenge_required")
            if any(part in text for part in (
                "incorrect password", "wrong password", "invalid password", "invalid verification code",
                "incorrect code", "authentication failed", "密码错误", "密码不正确", "验证码错误", "验证码不正确",
            )):
                raise ConversionError("login_rejected")
            if any(part in text for part in ("too many requests", "too many attempts", "rate limit", "尝试次数过多")):
                raise ConversionError("rate_limited")
            password = _visible(page, ('input[type="password"]',))
            email = _visible(page, (
                'input[type="email"]', 'input[autocomplete="username"]', 'input[name="email"]', 'input[name="username"]',
            ))
            code = _visible(page, (
                'input[autocomplete="one-time-code"]', 'input[name="totp"]', 'input[name="totp_code"]',
                'input[name="code"]', 'input[name="otp"]', 'input[name="verification_code"]',
                'input[inputmode="numeric"][maxlength="6"]',
            ))
            # A login hint may open the email-OTP page directly. Its normal password
            # option is still usable without having entered an email in this context.
            if not sent_password and not chose_password:
                switch = _named(page, "button", _PASSWORD_METHOD) or _named(page, "link", _PASSWORD_METHOD)
                if switch is not None:
                    _assert_origin(page, session)
                    check_network()
                    chose_password = True
                    switch.click()
                    continue
            phone = _visible(page, ('input[autocomplete="tel"]', 'input[name="phone_number"]', 'input[name="phone"]'))
            if phone is not None or (code is not None and any(part in text for part in (
                "check your inbox", "email verification", "code sent to your email", "sent you an email",
                "text message", "sms", "sent to your phone", "邮箱验证码", "邮件验证码", "短信验证码", "查看收件箱",
            ))):
                raise ConversionError("extra_verification_required")
            if password is not None and not sent_password:
                _assert_origin(page, session)
                check_network()
                if email is not None:
                    sent_email = True
                    if email.is_editable():
                        email.fill(account.email)
                    elif email.input_value().casefold() != account.email.casefold():
                        raise ConversionError("login_rejected")
                # fill() can expose values to JavaScript before throwing. Mark the
                # attempt first so ambiguous failures never replay authentication.
                sent_password = True
                check_network()
                password.fill(account.password)
                check_network()
                _submit(page, password, session)
                continue
            if email is not None and not sent_email:
                _assert_origin(page, session)
                check_network()
                sent_email = True
                email.fill(account.email)
                check_network()
                _submit(page, email, session)
                continue
            if code is not None and not sent_totp:
                is_authenticator = any(part in text for part in (
                    "authenticator", "authentication app", "authentication code", "two-factor", "two factor",
                    "验证器", "双重验证", "动态验证码",
                )) or code.get_attribute("name") in ("totp", "totp_code")
                if not is_authenticator:
                    raise ConversionError("extra_verification_required")
                if not account.totp_secret:
                    raise ConversionError("totp_secret_required")
                remaining = 30 - time.time() % 30
                if remaining < 3:
                    page.wait_for_timeout(int((remaining + 0.2) * 1000))
                _assert_origin(page, session)
                check_network()
                sent_totp = True
                code.fill(totp(account.totp_secret))
                check_network()
                _submit(page, code, session)
                continue
            if not consented and ("consent" in urlsplit(page.url).path or "authorize" in text or "授权" in text):
                consent = _named(page, "button", _CONSENT)
                if consent is not None:
                    _assert_origin(page, session)
                    check_network()
                    consented = True
                    consent.click()
                    continue
            page.wait_for_timeout(250)
        check_network()
        raise ConversionError("login_timeout", retryable=not (sent_email or sent_password or sent_totp or consented))
    except ConversionError:
        raise
    except BrowserError:
        if network_error:
            raise ConversionError(network_error[0]) from None
        if captured:
            return captured[0]
        raise ConversionError("browser_navigation_error", retryable=not (sent_email or sent_password or sent_totp or consented)) from None
    finally:
        context.close()
