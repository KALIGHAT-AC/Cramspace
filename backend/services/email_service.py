"""Configurable delivery for authentication messages."""
from __future__ import annotations

import asyncio
import os
import smtplib
import ssl
import logging
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from email.message import EmailMessage
from email.utils import formataddr

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Email could not be delivered or delivery configuration is incomplete."""


class SMTPEmailService:
    @staticmethod
    def _bool_setting(name: str, default: str) -> bool:
        value = os.environ.get(name, default).strip().lower()
        if value in {"1", "true", "yes", "on"}:
            return True
        if value in {"0", "false", "no", "off"}:
            return False
        raise EmailDeliveryError(f"Invalid {name} setting; use true or false.")

    def _configuration(self) -> dict:
        host = os.environ.get("SMTP_HOST", "").strip()
        sender = os.environ.get("SMTP_FROM_EMAIL", "").strip()
        if not host or not sender:
            raise EmailDeliveryError("Email delivery is not configured.")
        try:
            port = int(os.environ.get("SMTP_PORT", "587"))
        except ValueError:
            raise EmailDeliveryError("Email delivery is not configured.") from None
        if not 1 <= port <= 65535:
            raise EmailDeliveryError("Email delivery is not configured.")
        use_ssl = self._bool_setting("SMTP_USE_SSL", "false")
        use_tls = self._bool_setting("SMTP_USE_TLS", "true")
        if use_ssl and use_tls:
            raise EmailDeliveryError("Email delivery is not configured.")
        username = os.environ.get("SMTP_USERNAME", "").strip()
        password = os.environ.get("SMTP_PASSWORD", "")
        if bool(username) != bool(password):
            raise EmailDeliveryError("Email delivery is not configured.")
        if username and not (use_ssl or use_tls):
            raise EmailDeliveryError("SMTP authentication requires STARTTLS or implicit TLS.")
        sender_name = os.environ.get("SMTP_FROM_NAME", "Cramspace").strip() or "Cramspace"
        if any(char in sender_name for char in "\r\n"):
            raise EmailDeliveryError("Email delivery is not configured.")
        return {
            "host": host,
            "port": port,
            "sender": sender,
            "sender_name": sender_name,
            "username": username,
            "password": password,
            "use_ssl": use_ssl,
            "use_tls": use_tls,
        }

    def ensure_configured(self) -> None:
        self._configuration()

    @staticmethod
    def _send(configuration: dict, recipient: str, username: str, otp: str, expires_minutes: int) -> None:
        message = EmailMessage()
        message["Subject"] = "Verify Your Cramspace Account"
        message["From"] = formataddr((configuration["sender_name"], configuration["sender"]))
        message["To"] = recipient
        message.set_content(
            f"Hello {username},\n\n"
            "Thank you for joining Cramspace!\n\n"
            f"Your email verification code is: {otp}\n\n"
            f"This code will expire in {expires_minutes} minutes.\n\n"
            "If you did not attempt to create a Cramspace account, you can safely ignore this email.\n"
        )
        context = ssl.create_default_context()
        smtp_class = smtplib.SMTP_SSL if configuration["use_ssl"] else smtplib.SMTP
        connection = (
            smtp_class(configuration["host"], configuration["port"], timeout=15, context=context)
            if configuration["use_ssl"]
            else smtp_class(configuration["host"], configuration["port"], timeout=15)
        )
        with connection as client:
            if configuration["use_tls"]:
                client.starttls(context=context)
            if configuration["username"]:
                client.login(configuration["username"], configuration["password"])
            client.send_message(message)

    async def send_registration_otp(self, recipient: str, username: str, otp: str, expires_minutes: int = 5) -> None:
        configuration = self._configuration()
        try:
            await asyncio.to_thread(self._send, configuration, recipient, username, otp, expires_minutes)
        except EmailDeliveryError:
            raise
        except Exception as error:
            # SMTP errors often contain host/user/server diagnostics. Keep them out
            # of API responses and application logs; log only the exception class.
            error_type = type(error).__name__
            logger.error("SMTP verification delivery failed (%s)", error_type)
            if isinstance(error, (TimeoutError, OSError)):
                raise EmailDeliveryError(f"SMTP connection or delivery failed ({error_type}).") from None
            if isinstance(error, smtplib.SMTPAuthenticationError):
                raise EmailDeliveryError("SMTP authentication was rejected.") from None
            if isinstance(error, smtplib.SMTPRecipientsRefused):
                raise EmailDeliveryError("The SMTP server rejected the recipient.") from None
            if isinstance(error, smtplib.SMTPResponseException):
                raise EmailDeliveryError(f"The SMTP server rejected the message ({error.smtp_code}).") from None
            raise EmailDeliveryError(f"SMTP delivery failed ({error_type}).") from None


class BrevoEmailService:
    """Brevo transactional email delivery over HTTPS (no extra dependency)."""
    DEFAULT_API_URL = "https://api.brevo.com/v3/smtp/email"
    TIMEOUT_SECONDS = 15

    def _configuration(self) -> dict:
        api_key = os.environ.get("BREVO_API_KEY", "").strip()
        sender = os.environ.get("BREVO_FROM_EMAIL", "").strip()
        sender_name = os.environ.get("BREVO_FROM_NAME", "Cramspace").strip() or "Cramspace"
        api_url = os.environ.get("BREVO_API_URL", self.DEFAULT_API_URL).strip()
        if not api_key or not sender or not api_url.startswith("https://") or any(c in sender_name for c in "\r\n"):
            raise EmailDeliveryError("Email delivery is not configured.")
        return {"api_key": api_key, "sender": sender, "sender_name": sender_name, "api_url": api_url}

    def ensure_configured(self) -> None:
        self._configuration()

    @staticmethod
    def _send(configuration: dict, recipient: str, username: str, otp: str, expires_minutes: int) -> None:
        content = (
            f"Hello {username},\n\n"
            "Thank you for joining Cramspace!\n\n"
            f"Your email verification code is: {otp}\n\n"
            f"This code will expire in {expires_minutes} minutes.\n\n"
            "If you did not attempt to create a Cramspace account, you can safely ignore this email.\n"
        )
        payload = {
            "sender": {"name": configuration["sender_name"], "email": configuration["sender"]},
            "to": [{"email": recipient}],
            "subject": "Verify Your Cramspace Account",
            "textContent": content,
        }
        request = Request(
            configuration["api_url"], data=json.dumps(payload).encode("utf-8"),
            headers={"api-key": configuration["api_key"], "accept": "application/json", "content-type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=BrevoEmailService.TIMEOUT_SECONDS) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError("Unexpected email provider response")

    async def send_registration_otp(self, recipient: str, username: str, otp: str, expires_minutes: int = 5) -> None:
        configuration = self._configuration()
        try:
            await asyncio.to_thread(self._send, configuration, recipient, username, otp, expires_minutes)
        except Exception as error:
            error_type = type(error).__name__
            # Never log provider bodies, request data, credentials, or addresses.
            logger.error("Brevo verification delivery failed (%s)", error_type)
            if isinstance(error, HTTPError):
                error.close()
                raise EmailDeliveryError(f"Email provider rejected the message (HTTP {error.code}).") from None
            if isinstance(error, (TimeoutError, URLError, OSError)):
                raise EmailDeliveryError(f"Email provider connection or delivery failed ({error_type}).") from None
            raise EmailDeliveryError(f"Email provider delivery failed ({error_type}).") from None


async def get_email_service():
    provider = os.environ.get("EMAIL_PROVIDER", "smtp").strip().lower()
    if provider == "smtp":
        return SMTPEmailService()
    if provider == "brevo":
        return BrevoEmailService()
    raise EmailDeliveryError("Email delivery provider is not configured.")
