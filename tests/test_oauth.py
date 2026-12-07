"""Known RFC vectors and adversarial callbacks protect the real OAuth boundary."""
import base64
import hashlib
import importlib
import importlib.util
import json
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from a2ac import core


def token_fixture(claims):
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "eyJhbGciOiJSUzI1NiJ9." + encoded + ".test-only-signature"


class TotpTests(unittest.TestCase):
    def test_rfc6238_vectors(self):
        self.assertTrue(callable(getattr(core, "totp", None)), "TOTP generator is missing")
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        for timestamp, expected in [(59, "94287082"), (1111111109, "07081804"), (2000000000, "69279037")]:
            with self.subTest(timestamp=timestamp):
                self.assertEqual(core.totp(secret, timestamp, digits=8), expected)
        self.assertEqual(core.totp(secret, 59), "287082")


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("a2ac.oauth"), "OAuth module is missing")
        self.oauth = importlib.import_module("a2ac.oauth")
        self.config = self.oauth.OAuthConfig()
        self.session = self.oauth.OAuthSession.create(self.config, "owner@example.invalid", now=1000)

    def callback(self, **changes):
        from urllib.parse import urlencode
        params = {"code": "test-authorization-code", "state": self.session.state}
        params.update(changes)
        return self.config.redirect_uri + "?" + urlencode(params)

    def test_pkce_rfc7636_known_challenge(self):
        self.assertEqual(
            self.oauth.pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        )

    def test_authorize_link_binds_callback_and_unique_pkce_sessions(self):
        query = parse_qs(urlsplit(self.session.authorize_url).query)
        self.assertEqual(urlsplit(self.session.authorize_url).path, "/api/accounts/authorize")
        self.assertEqual(query["redirect_uri"], ["https://platform.openai.com/auth/callback"])
        self.assertEqual(query["scope"], ["openid profile email offline_access"])
        self.assertEqual(query["login_hint"], ["owner@example.invalid"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query.get("auth0Client"), "Platform SDK metadata missing")
        import uuid
        uuid.UUID(query["device_id"][0])
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.session.verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(query["code_challenge"], [expected])
        self.assertNotIn(self.session.verifier, self.session.authorize_url)
        second = self.oauth.OAuthSession.create(self.config, "owner@example.invalid", now=1000)
        self.assertNotEqual(second.state, self.session.state)
        self.assertNotEqual(second.verifier, self.session.verifier)

    def test_callback_returns_token_exchange_payload_without_network(self):
        payload = self.session.exchange_payload(self.callback(), now=1001)
        self.assertEqual(payload["code"], "test-authorization-code")
        self.assertEqual(payload["grant_type"], "authorization_code")
        self.assertEqual(payload["redirect_uri"], self.config.redirect_uri)
        self.assertEqual(payload["code_verifier"], self.session.verifier)
        self.assertNotIn("password", payload)

    def test_rejects_wrong_state_expiry_duplicate_and_wrong_origin(self):
        bad_callbacks = [
            self.callback(state="wrong-state"),
            self.callback().replace("platform.openai.com/", "platform.openai.com.evil.invalid/"),
            self.callback().replace("https://", "http://"),
            self.callback() + "&code=second-code",
            self.callback().replace("/auth/callback?", "/wrong?"),
            self.callback().replace("platform.openai.com", "evil@platform.openai.com"),
            self.callback().replace("platform.openai.com", "platform.openai.com:8443"),
            self.callback() + "#code=hidden",
        ]
        for callback in bad_callbacks:
            with self.subTest(callback=callback):
                with self.assertRaises(core.ConversionError):
                    self.session.exchange_payload(callback, now=1001)
        with self.assertRaisesRegex(core.ConversionError, "oauth_session_expired"):
            self.session.exchange_payload(self.callback(), now=2000)

    def test_code_cannot_be_replayed_with_same_session(self):
        self.session.exchange_payload(self.callback(), now=1001)
        with self.assertRaisesRegex(core.ConversionError, "oauth_session_used"):
            self.session.exchange_payload(self.callback(), now=1002)

    def test_provider_error_is_sanitized(self):
        with self.assertRaises(core.ConversionError) as raised:
            self.session.exchange_payload(
                self.config.redirect_uri + "?error=access_denied&error_description=PRIVATE-DATA", now=1001
            )
        self.assertNotIn("PRIVATE-DATA", str(raised.exception))

    def test_token_record_derives_actual_claims_and_expiry_without_copying_credentials(self):
        account = core.Account("owner@example.invalid", "never-export-password", "JBSWY3DPEHPK3PXP")
        tokens = {
            "access_token": "test-access-token", "refresh_token": "test-refresh-token",
            "id_token": token_fixture({
                "email": "owner@example.invalid", "nonce": self.session.nonce,
                "https://api.openai.com/auth": {"chatgpt_account_id": "actual-account-id"},
            }), "expires_in": 3600,
        }
        record = self.oauth.build_record(account, tokens, self.session, now=1700000000)
        self.assertEqual(record["email"], "owner@example.invalid")
        self.assertEqual(record["account_id"], "actual-account-id")
        self.assertEqual(record["type"], "openai")
        self.assertEqual(record["expired"], "2023-11-14T23:13:20Z")
        self.assertEqual(record["last_refresh"], "2023-11-14T22:13:20Z")
        self.assertEqual(set(record), {"access_token", "refresh_token", "id_token", "account_id", "email", "expired", "last_refresh", "type"})
        self.assertNotIn(account.password, json.dumps(record))
        self.assertNotIn(account.totp_secret, json.dumps(record))

    def test_missing_refresh_and_mismatched_account_or_nonce_fail_closed(self):
        account = core.Account("owner@example.invalid", "password", "")
        for claims, refresh in [
            ({"email": "other@example.invalid", "nonce": self.session.nonce}, "rt"),
            ({"email": "owner@example.invalid", "nonce": "other-session"}, "rt"),
            ({"email": "owner@example.invalid", "nonce": self.session.nonce}, ""),
        ]:
            with self.subTest(claims=claims, refresh=refresh):
                with self.assertRaises(core.ConversionError):
                    self.oauth.build_record(account, {
                        "access_token": "at", "refresh_token": refresh,
                        "id_token": token_fixture(claims), "expires_in": 3600,
                    }, self.session, now=1700000000)


if __name__ == "__main__":
    unittest.main()
