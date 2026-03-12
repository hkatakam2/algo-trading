"""Notification channel senders (FCM, SendGrid, Twilio).

Each sender is an async callable that accepts a Notification and returns
a DeliveryResult. Senders resolve credentials from environment variables
at call time (not import time) following the project's _env convention.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod

from algo_trading.logging import get_logger
from algo_trading.notification.models import (
    DeliveryResult,
    Notification,
    NotificationChannel,
)

_logger = get_logger("SYSTEM")


class ChannelSender(ABC):
    """Base class for notification channel senders."""

    channel: NotificationChannel

    @abstractmethod
    async def send(self, notification: Notification) -> DeliveryResult:
        """Send a notification and return the delivery result."""

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if credentials/config are available."""


class FCMSender(ChannelSender):
    """Firebase Cloud Messaging push notification sender."""

    channel = NotificationChannel.PUSH

    def __init__(self, credentials_env: str = "FCM_CREDENTIALS") -> None:
        self._credentials_env = credentials_env

    def is_configured(self) -> bool:
        return bool(os.environ.get(self._credentials_env))

    async def send(self, notification: Notification) -> DeliveryResult:
        try:
            credentials_path = os.environ.get(self._credentials_env, "")
            if not credentials_path:
                return DeliveryResult(
                    notification_id=notification.id,
                    channel=NotificationChannel.PUSH,
                    success=False,
                    error="FCM credentials not configured",
                )

            # Import firebase_admin lazily to avoid hard dependency
            import firebase_admin  # type: ignore[import-not-found]
            from firebase_admin import credentials, messaging

            # Initialize app if not already done
            if not firebase_admin._apps:
                cred = credentials.Certificate(credentials_path)
                firebase_admin.initialize_app(cred)

            message = messaging.Message(
                notification=messaging.Notification(
                    title=notification.title,
                    body=notification.body,
                ),
                topic="trading-alerts",
                data={
                    "priority": notification.priority.value,
                    "event_type": notification.event_type,
                    "notification_id": notification.id,
                    **({"symbol": notification.symbol} if notification.symbol else {}),
                },
            )

            response = messaging.send(message)
            _logger.info(
                "fcm_sent",
                notification_id=notification.id,
                fcm_response=str(response),
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.PUSH,
                success=True,
            )
        except Exception as exc:
            _logger.error(
                "fcm_send_failed",
                notification_id=notification.id,
                error=str(exc),
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.PUSH,
                success=False,
                error=str(exc),
            )


class SendGridSender(ChannelSender):
    """SendGrid email notification sender."""

    channel = NotificationChannel.EMAIL

    def __init__(
        self,
        api_key_env: str = "SENDGRID_API_KEY",
        from_address: str = "",
        to_address: str = "",
    ) -> None:
        self._api_key_env = api_key_env
        self._from_address = from_address
        self._to_address = to_address

    def is_configured(self) -> bool:
        return bool(os.environ.get(self._api_key_env) and self._from_address and self._to_address)

    async def send(self, notification: Notification) -> DeliveryResult:
        try:
            api_key = os.environ.get(self._api_key_env, "")
            if not api_key or not self._from_address or not self._to_address:
                return DeliveryResult(
                    notification_id=notification.id,
                    channel=NotificationChannel.EMAIL,
                    success=False,
                    error="SendGrid not fully configured",
                )

            from sendgrid import SendGridAPIClient  # type: ignore[import-not-found]
            from sendgrid.helpers.mail import Mail  # type: ignore[import-not-found]

            message = Mail(
                from_email=self._from_address,
                to_emails=self._to_address,
                subject=notification.title,
                plain_text_content=notification.body,
            )

            client = SendGridAPIClient(api_key)
            response = client.send(message)
            _logger.info(
                "email_sent",
                notification_id=notification.id,
                status_code=response.status_code,
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.EMAIL,
                success=True,
            )
        except Exception as exc:
            _logger.error(
                "email_send_failed",
                notification_id=notification.id,
                error=str(exc),
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.EMAIL,
                success=False,
                error=str(exc),
            )


class TwilioSender(ChannelSender):
    """Twilio SMS notification sender."""

    channel = NotificationChannel.SMS

    def __init__(
        self,
        account_sid_env: str = "TWILIO_ACCOUNT_SID",
        auth_token_env: str = "TWILIO_AUTH_TOKEN",  # noqa: S107
        from_number: str = "",
        to_number: str = "",
    ) -> None:
        self._account_sid_env = account_sid_env
        self._auth_token_env = auth_token_env
        self._from_number = from_number
        self._to_number = to_number

    def is_configured(self) -> bool:
        return bool(
            os.environ.get(self._account_sid_env)
            and os.environ.get(self._auth_token_env)
            and self._from_number
            and self._to_number
        )

    async def send(self, notification: Notification) -> DeliveryResult:
        try:
            account_sid = os.environ.get(self._account_sid_env, "")
            auth_token = os.environ.get(self._auth_token_env, "")
            if not account_sid or not auth_token or not self._from_number or not self._to_number:
                return DeliveryResult(
                    notification_id=notification.id,
                    channel=NotificationChannel.SMS,
                    success=False,
                    error="Twilio not fully configured",
                )

            from twilio.rest import Client  # type: ignore[import-not-found]

            client = Client(account_sid, auth_token)
            # SMS body: combine title and body, truncate to SMS limit
            sms_body = f"{notification.title}: {notification.body}"[:1600]

            message = client.messages.create(
                body=sms_body,
                from_=self._from_number,
                to=self._to_number,
            )
            _logger.info(
                "sms_sent",
                notification_id=notification.id,
                twilio_sid=message.sid,
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.SMS,
                success=True,
            )
        except Exception as exc:
            _logger.error(
                "sms_send_failed",
                notification_id=notification.id,
                error=str(exc),
            )
            return DeliveryResult(
                notification_id=notification.id,
                channel=NotificationChannel.SMS,
                success=False,
                error=str(exc),
            )
