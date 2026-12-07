"""Platform OAuth PKCE state and JSON mapping. No password-grant or Codex relabeling."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
import secrets
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

from .core import Account, ConversionError


@dataclass(frozen=True)
class OAuthConfig:
    authorize_endpoint: str = "https://auth.openai.com/api/accounts/authorize"
    token_endpoint: str = "https://auth.openai.com/api/accounts/oauth/token"
    redirect_uri: str = "https://platform.openai.com/auth/callback"
    issuer: str = "https://auth.openai.com"
    client_id: str = "app_2SKx67EdpoN0G6j64rFvigXD"
    audience: str = "https://api.openai.com/v1"
    auth0_client: str = "eyJuYW1lIjoiYXV0aDAtc3BhLWpzIiwidmVyc2lvbiI6IjEuMjEuMCJ9"
    login_origins: tuple[str, ...] = ("https://auth.openai.com", "https://auth0.openai.com")
    session_ttl: int = 600


def pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


@dataclass
class OAuthSession:
    config: OAuthConfig
    authorize_url: str = field(repr=False)
    verifier: str = field(repr=False)
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    created: float
    used: bool = False

    @classmethod
    def create(cls, config: OAuthConfig, email: str, *, now: float | None = None) -> OAuthSession:
        verifier = secrets.token_urlsafe(48)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        params = {
            "issuer": config.issuer,
            "client_id": config.client_id,
            "audience": config.audience,
            "redirect_uri": config.redirect_uri,
            "device_id": str(uuid.uuid4()),
            "auth0Client": config.auth0_client,
            "max_age": "0",
            "scope": "openid profile email offline_access",
            "response_type": "code",
            "response_mode": "query",
            "screen_hint": "login_or_signup",
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "login_hint": email,
        }
        return cls(config, config.authorize_endpoint + "?" + urlencode(params), verifier, state, nonce,
                   time.time() if now is None else now)

    def exchange_payload(self, callback: str, *, now: float | None = None) -> dict[str, str]:
        if self.used:
            raise ConversionError("oauth_session_used")
        stamp = time.time() if now is None else now
        if stamp - self.created > self.config.session_ttl or stamp < self.created:
            raise ConversionError("oauth_session_expired")
        try:
            actual, expected = urlsplit(callback), urlsplit(self.config.redirect_uri)
            if (actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
                raise ConversionError("invalid_callback_origin")
            if actual.username or actual.password or actual.fragment:
                raise ConversionError("invalid_callback")
            params = parse_qs(actual.query, keep_blank_values=True, max_num_fields=20)
        except ValueError:
            raise ConversionError("invalid_callback") from None
        if "error" in params:
            raise ConversionError("authorization_denied")
        if len(params.get("code", [])) != 1 or len(params.get("state", [])) != 1:
            raise ConversionError("invalid_callback")
        code, state = params["code"][0], params["state"][0]
        if not code or len(code) > 4096:
            raise ConversionError("invalid_callback")
        if not hmac.compare_digest(state.encode(), self.state.encode()):
            raise ConversionError("oauth_state_mismatch")
        self.used = True  # Never retry an authorization code or reuse a consumed session.
        return {
            "client_id": self.config.client_id,
            "grant_type": "authorization_code",
            "redirect_uri": self.config.redirect_uri,
            "code_verifier": self.verifier,
            "code": code,
        }


def _claims(token: str) -> dict:
    """Read metadata ONLY from tokens received directly from the TLS-verified provider.

    This is not a JWT signature verifier and must never be used to authenticate an
    arbitrary imported token. The application does not accept imported token JSON.
    """
    try:
        if not isinstance(token, str) or len(token) > 128 * 1024:
            return {}
        parts = token.split(".")
        if len(parts) != 3:
            return {}
        raw = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def build_record(account: Account, tokens: dict, session: OAuthSession, *, now: float | None = None) -> dict:
    """Map a direct provider response to the requested flat schema, without invented IDs."""
    if not isinstance(tokens, dict):
        raise ConversionError("invalid_token_response")
    for name in ("access_token", "refresh_token", "id_token"):
        if not isinstance(tokens.get(name), str) or not tokens[name].strip():
            raise ConversionError("missing_" + name)
    identity = _claims(tokens["id_token"])
    access = _claims(tokens["access_token"])
    profile = access.get("https://api.openai.com/profile", {})
    if not isinstance(profile, dict):
        profile = {}
    email = identity.get("email") or profile.get("email")
    if not isinstance(email, str) or email.casefold() != account.email.casefold():
        raise ConversionError("token_account_mismatch")
    nonce = identity.get("nonce")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), session.nonce.encode()):
        raise ConversionError("token_nonce_mismatch")
    stamp = time.time() if now is None else now
    try:
        lifetime = int(tokens["expires_in"])
        if not 0 < lifetime <= 366 * 24 * 3600:
            raise ValueError
        expires = stamp + lifetime
    except (TypeError, ValueError, KeyError, OverflowError):
        raise ConversionError("invalid_token_expiry") from None
    account_id = ""
    for claims in (identity, access):
        auth = claims.get("https://api.openai.com/auth", {})
        if isinstance(auth, dict) and isinstance(auth.get("chatgpt_account_id"), str):
            account_id = auth["chatgpt_account_id"]
            break
    def date(value: float) -> str:
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return {
        "access_token": tokens["access_token"],
        "account_id": account_id,
        "email": email,
        "expired": date(expires),
        "id_token": tokens["id_token"],
        "last_refresh": date(stamp),
        "refresh_token": tokens["refresh_token"],
        "type": "openai",
    }
