"""TLS-verified, no-redirect OAuth token requests using the Python standard library."""
from __future__ import annotations

import base64
import json
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .core import ConversionError
from .oauth import OAuthConfig
from .runtime import ProxyConfig


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _FixedProxy(ProxyHandler):
    """Explicit proxy wins over NO_PROXY; never silently send tokens directly."""

    def __init__(self, config: ProxyConfig):
        self.config = config
        super().__init__({"http": config.server, "https": config.server})

    def proxy_open(self, request, proxy, original_type):
        if self.config.username or self.config.password:
            basic = base64.b64encode(f"{self.config.username}:{self.config.password}".encode()).decode("ascii")
            request.add_header("Proxy-Authorization", "Basic " + basic)
        request.set_proxy(urlsplit(self.config.server).netloc, "http")
        return None


def exchange_tokens(config: OAuthConfig, payload: dict[str, str], *, timeout: float = 30,
                    proxy: ProxyConfig | None = None) -> dict:
    endpoint = urlsplit(config.token_endpoint)
    # HTTP is only for the local fixture server, never a remote provider.
    if endpoint.scheme != "https" and not (
        endpoint.scheme == "http" and endpoint.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        raise ConversionError("insecure_token_endpoint")
    if endpoint.username or endpoint.password or endpoint.fragment:
        raise ConversionError("invalid_token_endpoint")
    request = Request(config.token_endpoint, data=json.dumps(payload).encode("utf-8"), headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "a2ac-local/1.0",
        "Origin": config.redirect_uri.rsplit("/auth/callback", 1)[0],
        "auth0-client": config.auth0_client,
    }, method="POST")
    # Do not silently inherit a machine-wide proxy: credentials go directly to the provider.
    opener = build_opener(_FixedProxy(proxy) if proxy else ProxyHandler({}),
                          HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ConversionError("invalid_token_response")
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise ConversionError(f"token_http_{code}") from None
    except (URLError, TimeoutError, socket.timeout, OSError):
        raise ConversionError("token_network_error") from None
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ConversionError("invalid_token_response") from None
    if not isinstance(value, dict) or not value.get("access_token"):
        raise ConversionError("invalid_token_response")
    return value
