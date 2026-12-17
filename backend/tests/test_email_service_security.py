"""SMTP transport configuration tests; never sends real email."""
import asyncio
import os
import unittest
from unittest.mock import MagicMock, patch

from services.email_service import EmailDeliveryError, SMTPEmailService


class SMTPConfigurationTests(unittest.TestCase):
    def configured(self, **values):
        env = {
            "SMTP_HOST": "smtp.test.invalid", "SMTP_PORT": "587",
            "SMTP_FROM_EMAIL": "noreply@example.invalid",
            "SMTP_USE_TLS": "true", "SMTP_USE_SSL": "false",
        }
        env.update(values)
        # Tests must not inherit developer/CI SMTP credentials that could
        # change the security posture of a case intended to be unauthenticated.
        return patch.dict(os.environ, env, clear=True)

    def test_starttls_enabled(self):
        with self.configured():
            config = SMTPEmailService()._configuration()
        self.assertTrue(config["use_tls"])
        self.assertFalse(config["use_ssl"])

    def test_tls_can_be_explicitly_disabled_without_authentication(self):
        with self.configured(SMTP_USE_TLS="off"):
            self.assertFalse(SMTPEmailService()._configuration()["use_tls"])

    def test_invalid_boolean_fails_closed(self):
        for value in ("maybe", "", "enabled"):
            with self.subTest(value=value), self.configured(SMTP_USE_TLS=value):
                with self.assertRaises(EmailDeliveryError):
                    SMTPEmailService()._configuration()

    def test_implicit_tls_configuration(self):
        with self.configured(SMTP_PORT="465", SMTP_USE_TLS="false", SMTP_USE_SSL="true"):
            config = SMTPEmailService()._configuration()
        self.assertTrue(config["use_ssl"])
        self.assertFalse(config["use_tls"])

    def test_starttls_is_negotiated_before_authentication(self):
        client = MagicMock()
        client.__enter__.return_value = client
        with self.configured(SMTP_USERNAME="user", SMTP_PASSWORD="pw"), \
             patch("services.email_service.smtplib.SMTP", return_value=client):
            SMTPEmailService._send(SMTPEmailService()._configuration(), "user@example.invalid", "User", "123456", 5)
        client.starttls.assert_called_once()
        client.login.assert_called_once_with("user", "pw")

    def test_implicit_tls_uses_ssl_client_without_starttls(self):
        client = MagicMock()
        client.__enter__.return_value = client
        with self.configured(SMTP_PORT="465", SMTP_USE_TLS="false", SMTP_USE_SSL="true"), \
             patch("services.email_service.smtplib.SMTP_SSL", return_value=client):
            SMTPEmailService._send(SMTPEmailService()._configuration(), "user@example.invalid", "User", "123456", 5)
        client.starttls.assert_not_called()

    def test_conflicting_tls_modes_are_rejected(self):
        with self.configured(SMTP_USE_TLS="true", SMTP_USE_SSL="true"):
            with self.assertRaises(EmailDeliveryError):
                SMTPEmailService()._configuration()

    def test_authentication_requires_encrypted_transport(self):
        with self.configured(SMTP_USERNAME="user", SMTP_PASSWORD="pw", SMTP_USE_TLS="false"):
            with self.assertRaises(EmailDeliveryError):
                SMTPEmailService()._configuration()

    def test_smtp_connection_failure_is_sanitized(self):
        with self.configured(), patch("services.email_service.asyncio.to_thread", side_effect=OSError("smtp.test.invalid secret-password")):
            with self.assertRaises(EmailDeliveryError) as error:
                asyncio.run(SMTPEmailService().send_registration_otp("user@example.invalid", "User", "123456"))
        self.assertNotIn("smtp.test.invalid", str(error.exception))
        self.assertNotIn("secret-password", str(error.exception))


if __name__ == "__main__":
    unittest.main()
