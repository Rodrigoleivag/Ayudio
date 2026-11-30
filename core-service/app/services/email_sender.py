"""Email delivery backends (console for dev/tests, SMTP for production)."""

from email.message import EmailMessage
from email.utils import formataddr

import aiosmtplib

from ..config import get_settings
from ..logging import get_logger

log = get_logger(__name__)


async def send_email(payload: dict) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["Subject"] = payload["subject"]
    msg["From"] = formataddr((payload.get("from_name") or "Ayudio", s.email_from_address))
    msg["To"] = payload["to"]
    if payload.get("reply_to"):
        msg["Reply-To"] = payload["reply_to"]
    msg.set_content(payload.get("text") or "")
    msg.add_alternative(payload["html"], subtype="html")
    if payload.get("ics"):
        msg.add_attachment(
            payload["ics"].encode(),
            maintype="text",
            subtype="calendar",
            filename="reserva.ics",
            params={"method": "PUBLISH"},
        )

    if s.email_backend == "console":
        log.info("email_console", to=payload["to"], subject=payload["subject"], has_ics=bool(payload.get("ics")))
        return
    await aiosmtplib.send(
        msg,
        hostname=s.smtp_host,
        port=s.smtp_port,
        username=s.smtp_username,
        password=s.smtp_password,
        start_tls=s.smtp_starttls,
        timeout=30,
    )
    log.info("email_sent", to=payload["to"], subject=payload["subject"])
