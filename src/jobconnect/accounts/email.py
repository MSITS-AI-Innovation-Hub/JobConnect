"""
Sending emails: an outbox folder for development (open the .html files in a browser), and
Amazon SES for AWS.

Every email carries a List-Unsubscribe header so mail apps can show their own unsubscribe
button, and the address only appears in the message itself, never in logs or file names.
"""

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr
from pathlib import Path
from typing import Optional, Protocol

from jobconnect.config import settings

logger = logging.getLogger("jobconnect.accounts")


@dataclass
class OutgoingEmail:
    user_id: str  # for file names and logs; the address is only in `to`
    to: str
    subject: str
    html: str
    text: str
    unsubscribe_url: str


def to_mime(email: OutgoingEmail, sender: str) -> MimeMessage:
    message = MimeMessage()
    message["From"] = formataddr(("JobConnect", sender))
    message["To"] = email.to
    message["Subject"] = email.subject
    message["List-Unsubscribe"] = f"<{email.unsubscribe_url}>"
    message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    return message


class EmailSender(Protocol):
    sends_real_email: bool

    def send(self, email: OutgoingEmail) -> None: ...


class OutboxSender:
    """Writes each email as .html, .txt, and .eml files instead of sending it."""

    sends_real_email = False

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def send(self, email: OutgoingEmail) -> None:
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        stem = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{email.user_id}"
        mime = to_mime(email, settings.email_from or "jobs@example.org")
        for suffix, content in ((".html", email.html), (".txt", email.text),
                                (".eml", mime.as_string())):
            path = self.folder / (stem + suffix)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
        logger.info("digest_outbox user=%s", email.user_id)


class SESSender:
    """Sends through Amazon SES (API v2) as a raw MIME message."""

    sends_real_email = True

    def __init__(self, sender: str, client=None):
        self.sender = sender
        self._client = client

    def _get_client(self):
        if self._client is None:
            import boto3

            self._client = boto3.client("sesv2", region_name=settings.aws_region)
        return self._client

    def send(self, email: OutgoingEmail) -> None:
        self._get_client().send_email(
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [email.to]},
            Content={"Raw": {"Data": to_mime(email, self.sender).as_bytes()}},
        )
        logger.info("digest_sent user=%s", email.user_id)


def get_sender(kind: Optional[str] = None) -> EmailSender:
    kind = kind or settings.email_sender
    if kind == "outbox":
        return OutboxSender(Path(settings.email_outbox_dir))
    if kind == "ses":
        if not settings.email_from:
            raise ValueError("EMAIL_FROM is required when EMAIL_SENDER=ses")
        return SESSender(settings.email_from)
    raise ValueError(f"Unknown EMAIL_SENDER {kind!r}; expected 'outbox' or 'ses'")
