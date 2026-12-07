"""Credential parsing and safe, fixed-code errors (standard library only)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
import re


class ConversionError(Exception):
    """Only fixed error codes and source line numbers may reach logs."""

    def __init__(self, code: str, line: int | None = None, *, retryable: bool = False):
        self.code = code
        self.line = line
        self.retryable = retryable
        super().__init__(f"{code} (line {line})" if line is not None else code)


@dataclass(frozen=True)
class Account:
    email: str
    password: str = field(repr=False)
    totp_secret: str = field(repr=False)
    line: int = 0


def normalize_secret(value: str) -> str:
    normalized = re.sub(r"[\s-]", "", value).upper().rstrip("=")
    if not normalized:
        return ""
    try:
        decoded = base64.b32decode(normalized + "=" * (-len(normalized) % 8))
    except (ValueError, binascii.Error):
        raise ConversionError("invalid_totp_secret") from None
    if len(decoded) < 10:
        raise ConversionError("invalid_totp_secret")
    return normalized


def totp(secret: str, timestamp: float | None = None, *, digits: int = 6) -> str:
    """RFC 6238 HMAC-SHA1, 30-second steps; secrets never leave this process."""
    normalized = normalize_secret(secret)
    if not normalized or digits not in (6, 8):
        raise ConversionError("invalid_totp_secret")
    stamp = time.time() if timestamp is None else timestamp
    key = base64.b32decode(normalized + "=" * (-len(normalized) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(stamp) // 30), hashlib.sha1).digest()
    offset = digest[-1] & 15
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10 ** digits)).zfill(digits)


def parse_accounts(text: str) -> list[Account]:
    accounts: list[Account] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.lstrip("﻿").splitlines(), 1):
        if not raw.strip():
            continue
        parts = raw.split("----")
        if len(parts) != 3:
            raise ConversionError("invalid_record", number)
        email, password, secret = parts
        email = email.strip()
        if not re.fullmatch(r"[^@\s/\\\x00-\x1f]+@[^@\s/\\\x00-\x1f]+\.[^@\s/\\\x00-\x1f]+", email):
            raise ConversionError("invalid_email", number)
        if not password or any(ord(char) < 32 for char in password):
            raise ConversionError("invalid_password", number)
        if email.casefold() in seen:
            raise ConversionError("duplicate_account", number)
        try:
            secret = normalize_secret(secret)
        except ConversionError as exc:
            raise ConversionError(exc.code, number) from None
        accounts.append(Account(email, password, secret, number))
        seen.add(email.casefold())
    if not accounts:
        raise ConversionError("empty_input")
    return accounts


def read_accounts(path: Path) -> list[Account]:
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            raise ConversionError("input_too_large")
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise ConversionError("input_unreadable") from None
    return parse_accounts(text)
