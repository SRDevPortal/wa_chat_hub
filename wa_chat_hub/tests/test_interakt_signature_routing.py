import hashlib
import hmac
from unittest import TestCase
from unittest.mock import patch

from wa_chat_hub.api.webhook import _match_interakt_channels_by_signature


class Account:
    def __init__(self, secret):
        self.secret = secret

    def get_password(self, fieldname, raise_exception=True):
        if not self.secret and raise_exception:
            raise ValueError("Password not found")
        return self.secret


class TestInteraktSignatureRouting(TestCase):
    body = b'{"type":"message_received"}'

    def match(self, accounts, signing_secret="valid-secret"):
        signature = "sha256=" + hmac.new(
            signing_secret.encode(), self.body, hashlib.sha256
        ).hexdigest()
        with (
            patch("wa_chat_hub.api.webhook._get_interakt_signature_header", return_value=signature),
            patch("wa_chat_hub.api.webhook.safe_ai_get_doc", side_effect=lambda dt, name: accounts[name]),
        ):
            return _match_interakt_channels_by_signature(list(accounts), self.body)

    def test_missing_secret_does_not_block_valid_account_in_either_order(self):
        for names in (("incomplete", "valid"), ("valid", "incomplete")):
            with self.subTest(order=names):
                accounts = {
                    name: Account("valid-secret" if name == "valid" else None)
                    for name in names
                }
                self.assertEqual(self.match(accounts), ["valid"])

    def test_missing_secret_does_not_allow_invalid_signature(self):
        accounts = {"incomplete": Account(None), "valid": Account("valid-secret")}
        self.assertEqual(self.match(accounts, signing_secret="wrong-secret"), [])

    def test_only_incomplete_accounts_cannot_match(self):
        self.assertEqual(self.match({"incomplete": Account(None)}), [])

    def test_duplicate_secrets_preserve_ambiguity(self):
        accounts = {
            "first": Account("valid-secret"),
            "incomplete": Account(None),
            "second": Account("valid-secret"),
        }
        self.assertEqual(self.match(accounts), ["first", "second"])
