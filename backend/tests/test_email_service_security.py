"""SMTP transport configuration tests; never sends real email."""
import asyncio
import os
import unittest
from unittest.mock import MagicMock, patch

from services.email_service import BrevoEmailService, EmailDeliveryError, SMTPEmailService, get_email_service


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


class BrevoEmailServiceTests(unittest.TestCase):
    def configured(self):
        return patch.dict(os.environ, {
            "BREVO_API_KEY": "private-api-key", "BREVO_FROM_EMAIL": "sender@gmail.com",
            "BREVO_FROM_NAME": "Cramspace", "BREVO_API_URL": BrevoEmailService.DEFAULT_API_URL,
        }, clear=True)

    def test_sends_transactional_email_over_https(self):
        response = MagicMock()
        response.status = 201
        response.__enter__.return_value = response
        with self.configured(), patch("services.email_service.urlopen", return_value=response) as send:
            asyncio.run(BrevoEmailService().send_registration_otp("learner@example.com", "Learner", "123456"))
        request = send.call_args.args[0]
        import json
        body = json.loads(request.data)
        self.assertEqual(request.full_url, BrevoEmailService.DEFAULT_API_URL)
        self.assertEqual(request.get_header("Api-key"), "private-api-key")
        self.assertEqual(body["sender"]["email"], "sender@gmail.com")
        self.assertEqual(body["to"][0]["email"], "learner@example.com")
        self.assertIn("123456", body["textContent"])
        self.assertEqual(send.call_args.kwargs["timeout"], BrevoEmailService.TIMEOUT_SECONDS)

    def test_connection_and_timeout_failures_are_sanitized(self):
        for failure in (OSError("private-api-key learner@example.com 123456"), TimeoutError("secret")):
            with self.subTest(failure=type(failure).__name__), self.configured(), \
                 patch("services.email_service.urlopen", side_effect=failure), \
                 self.assertLogs("services.email_service", level="ERROR") as logs:
                with self.assertRaises(EmailDeliveryError) as caught:
                    asyncio.run(BrevoEmailService().send_registration_otp("learner@example.com", "Learner", "123456"))
            for secret in ("private-api-key", "learner@example.com", "123456", "secret"):
                self.assertNotIn(secret, str(caught.exception))
                self.assertNotIn(secret, " ".join(logs.output))

    def test_http_errors_are_sanitized(self):
        from urllib.error import HTTPError
        failure = HTTPError("https://api.invalid", 401, "private-api-key", {}, None)
        with self.configured(), patch("services.email_service.urlopen", side_effect=failure):
            with self.assertRaises(EmailDeliveryError) as caught:
                asyncio.run(BrevoEmailService().send_registration_otp("learner@example.com", "Learner", "123456"))
        self.assertIn("HTTP 401", str(caught.exception))
        self.assertNotIn("private-api-key", str(caught.exception))

    def test_configuration_and_provider_selection(self):
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "brevo"}, clear=True):
            self.assertIsInstance(asyncio.run(get_email_service()), BrevoEmailService)
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "smtp"}, clear=True):
            self.assertIsInstance(asyncio.run(get_email_service()), SMTPEmailService)
        with patch.dict(os.environ, {"BREVO_API_KEY": "", "BREVO_FROM_EMAIL": "sender@gmail.com"}, clear=True):
            with self.assertRaises(EmailDeliveryError):
                BrevoEmailService().ensure_configured()


if __name__ == "__main__":
    unittest.main()
