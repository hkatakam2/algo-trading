"""EOD report email sender.

Sends the HTML report via SendGrid with CSV trade detail as an attachment.
Reuses the existing SendGrid configuration from the notification service.
"""

from __future__ import annotations

import base64
import os

from algo_trading.config.models import EmailConfig
from algo_trading.logging import get_logger

logger = get_logger("SYSTEM")


class EODReportSender:
    """Sends EOD report as HTML email with CSV attachment via SendGrid.

    Parameters
    ----------
    config:
        Email configuration (SendGrid API key, from/to addresses).
    """

    def __init__(self, config: EmailConfig) -> None:
        self._config = config

    def is_configured(self) -> bool:
        return bool(
            os.environ.get(self._config.api_key_env)
            and self._config.from_address
            and self._config.to_address
        )

    async def send(
        self,
        *,
        subject: str,
        html_body: str,
        csv_content: str | None = None,
        csv_filename: str | None = None,
    ) -> bool:
        """Send the EOD report email.

        Returns True on success, False on failure.
        """
        api_key = os.environ.get(self._config.api_key_env, "")
        if not api_key or not self._config.from_address or not self._config.to_address:
            logger.warning("eod_report_email_not_configured")
            return False

        try:
            from sendgrid import SendGridAPIClient  # type: ignore[import-not-found]
            from sendgrid.helpers.mail import (  # type: ignore[import-not-found]
                Attachment,
                ContentId,
                Disposition,
                FileContent,
                FileName,
                FileType,
                Mail,
            )

            message = Mail(
                from_email=self._config.from_address,
                to_emails=self._config.to_address,
                subject=subject,
                html_content=html_body,
            )

            if csv_content and csv_filename:
                encoded = base64.b64encode(csv_content.encode("utf-8")).decode("utf-8")
                attachment = Attachment(
                    FileContent(encoded),
                    FileName(csv_filename),
                    FileType("text/csv"),
                    Disposition("attachment"),
                    ContentId("eod-trades"),
                )
                message.attachment = attachment

            client = SendGridAPIClient(api_key)
            response = client.send(message)

            logger.info(
                "eod_report_email_sent",
                status_code=response.status_code,
                to=self._config.to_address,
            )
            return True

        except Exception:
            logger.exception("eod_report_email_failed")
            return False
