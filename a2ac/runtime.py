"""Validated shared settings. Proxy credentials stay in memory, never public state."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .core import ConversionError


@dataclass(frozen=True)
class ProxyConfig:
    server: str
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    @classmethod
    def parse(cls, server: str, username: str = "", password: str = "") -> ProxyConfig:
        try:
            if not all(isinstance(value, str) for value in (server, username, password)):
                raise ValueError
            if any(ord(char) < 32 for value in (server, username, password) for char in value):
                raise ValueError
            parts = urlsplit(server)
            if (parts.scheme != "http" or not parts.hostname or parts.username is not None
                    or parts.password is not None or parts.path not in ("", "/") or parts.query
                    or parts.fragment or not parts.port or not 1 <= parts.port <= 65535
                    or any(char.isspace() for char in server) or len(server) > 2048
                    or len(username) > 256 or len(password) > 1024 or ":" in username):
                raise ValueError
            return cls(f"http://{parts.netloc}", username, password)
        except (ValueError, TypeError):
            raise ConversionError("invalid_proxy") from None

    def browser_settings(self) -> dict:
        values = {"server": self.server}
        if self.username or self.password:
            values.update(username=self.username, password=self.password)
        return values


@dataclass(frozen=True)
class RunOptions:
    output: Path = Path("output")
    browser: str = "auto"
    timeout: int = 120
    limit: int | None = None
    headless: bool = False
    overwrite: bool = False
    retries: int = 1
    proxy: ProxyConfig | None = field(default=None, repr=False)

    @classmethod
    def from_dict(cls, data: dict) -> RunOptions:
        if not isinstance(data, dict) or set(data) - {"output", "browser", "timeout", "limit", "headless", "overwrite", "retries", "proxy"}:
            raise ConversionError("invalid_options")
        values = dict(data)
        output = values.pop("output", "output")
        if not isinstance(output, str) or not output.strip() or len(output) > 2048 or any(ord(c) < 32 for c in output):
            raise ConversionError("invalid_options")
        for name, low, high in (("timeout", 10, 600), ("retries", 0, 3), ("limit", 1, 1000)):
            value = values.get(name)
            if value is not None and (type(value) is not int or not low <= value <= high):
                raise ConversionError("invalid_options")
            if name != "limit" and name in values and value is None:
                raise ConversionError("invalid_options")
        for name in ("headless", "overwrite"):
            if name in values and type(values[name]) is not bool:
                raise ConversionError("invalid_options")
        if values.get("browser", "auto") not in ("auto", "chrome", "msedge", "chromium"):
            raise ConversionError("invalid_options")
        proxy = values.pop("proxy", None)
        if proxy is not None:
            if not isinstance(proxy, dict) or set(proxy) - {"server", "username", "password"}:
                raise ConversionError("invalid_proxy")
            proxy = ProxyConfig.parse(proxy.get("server", ""), proxy.get("username", ""), proxy.get("password", ""))
        return cls(output=Path(output).expanduser(), proxy=proxy, **values)

    def public(self) -> dict:
        return {"output": str(self.output), "browser": self.browser, "timeout": self.timeout,
                "limit": self.limit, "headless": self.headless, "overwrite": self.overwrite,
                "retries": self.retries, "proxy_enabled": self.proxy is not None}
