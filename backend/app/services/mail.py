"""Outgoing email. Backends: console (dev), memory (tests), smtp (production)."""
from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import get_settings

log = logging.getLogger("clipforge.mail")


@dataclass
class Mail:
    to: str
    subject: str
    body: str


OUTBOX: list[Mail] = []  # memory backend (tests)


def send(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if s.mail_backend == "memory":
        OUTBOX.append(Mail(to, subject, body))
    elif s.mail_backend == "file":  # dev / e2e only: one .txt per email in MAIL_DIR
        if s.env == "production":
            raise RuntimeError("file mail backend is not allowed in production")
        import pathlib
        import time
        d = pathlib.Path(s.mail_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{time.time_ns()}.txt").write_text(f"To: {to}\nSubject: {subject}\n\n{body}", encoding="utf-8")
    elif s.mail_backend == "smtp":
        if not s.smtp_host:
            raise RuntimeError("mail_backend=smtp but SMTP_HOST is not set")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = s.mail_from, to, subject
        msg.set_content(body)
        import ssl
        # Verified TLS: smtplib's starttls() without a context does NOT check the certificate, which would let anyone
        # on the path read verification/reset links (found in Phase 12). SMTP_CA_FILE trusts a private CA (staging).
        ctx = ssl.create_default_context(cafile=s.smtp_ca_file) if s.smtp_ca_file else ssl.create_default_context()
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
            smtp.starttls(context=ctx)
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password.get_secret_value())
            smtp.send_message(msg)
    else:
        if s.env == "production":
            raise RuntimeError("console mail backend is not allowed in production")
        log.warning("DEV EMAIL to=%s subject=%s\n%s", to, subject, body)
