"""Check-in email: an opt-in weekly reminder, through the person's own SMTP account, about
Submitted Applications with no Outcome. It goes only to their own address, names no employers or
jobs, and the app never reads a mailbox.
"""

import logging
import os
import re
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

from job_copilot.db import UserId, connect
from job_copilot.funnel import CHECK_IN_DAYS

router = APIRouter()
log = logging.getLogger(__name__)

# At most one Check-in email this often.
EMAIL_EVERY = timedelta(days=7)
# 465 is SMTP over SSL; any other port must upgrade with STARTTLS. Plain SMTP is never used.
SSL_PORT = 465
SUBJECT = "Job Copilot: did you hear back?"
NO_KEY = (
    "Check-in emails need CHECK_IN_EMAIL_KEY in your .env file, to encrypt your email password. "
    ".env.example shows how to make one."
)


def _fernet() -> Fernet | None:
    """None without a usable key in .env."""
    try:
        return Fernet(os.environ.get("CHECK_IN_EMAIL_KEY", "").encode())
    except ValueError:
        return None


def app_url() -> str:
    return f"http://localhost:{os.environ.get('WEB_PORT', '8765')}"


class EmailSettings(BaseModel):
    key_configured: bool
    enabled: bool
    address: str | None
    host: str | None
    port: int | None
    username: str | None
    # The password itself never leaves the server.
    password_saved: bool
    offer_answered: bool
    last_sent_at: datetime | None


class NewSettings(BaseModel):
    enabled: bool
    address: str
    host: str
    port: int
    username: str
    # None keeps the saved password.
    password: str | None = None

    @field_validator("address")
    @classmethod
    def _one_address(cls, value: str) -> str:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()):
            raise ValueError("Enter one email address, like you@example.com.")
        return value.strip()

    @field_validator("host", "username")
    @classmethod
    def _no_spaces(cls, value: str) -> str:
        if not value.strip() or re.search(r"\s", value.strip()):
            raise ValueError("Enter this without spaces.")
        return value.strip()

    @field_validator("port")
    @classmethod
    def _port(cls, value: int) -> int:
        if not 0 < value < 65536:
            raise ValueError("Enter a port from 1 to 65535: usually 587 or 465.")
        return value


def _row(conn: Any, user_id: UUID) -> dict[str, Any]:
    """The person's row, made on first use so the unsubscribe token always exists."""
    conn.execute(
        """INSERT INTO check_in_email (user_id, unsubscribe_token) VALUES (%s, %s)
           ON CONFLICT DO NOTHING""",
        (user_id, secrets.token_urlsafe(32)),
    )
    row: dict[str, Any] = conn.execute(
        "SELECT * FROM check_in_email WHERE user_id = %s", (user_id,)
    ).fetchone()
    return row


def _view(row: dict[str, Any]) -> EmailSettings:
    return EmailSettings(
        key_configured=_fernet() is not None,
        enabled=row["enabled"],
        address=row["address"],
        host=row["host"],
        port=row["port"],
        username=row["username"],
        password_saved=row["password_encrypted"] is not None,
        offer_answered=row["offer_answered"],
        last_sent_at=row["last_sent_at"],
    )


@router.get("/api/check-in-email")
def get_settings(user_id: UserId) -> EmailSettings:
    with connect() as conn:
        return _view(_row(conn, user_id))


@router.put("/api/check-in-email")
def save_settings(new: NewSettings, user_id: UserId) -> EmailSettings:
    fernet = _fernet()
    if fernet is None:
        raise HTTPException(409, NO_KEY)
    with connect() as conn:
        row = _row(conn, user_id)
        password = (
            fernet.encrypt(new.password.encode()) if new.password else row["password_encrypted"]
        )
        if new.enabled and password is None:
            raise HTTPException(422, "Enter your email password to turn Check-in emails on.")
        conn.execute(
            """UPDATE check_in_email SET enabled = %s, address = %s, host = %s, port = %s,
                      username = %s, password_encrypted = %s, offer_answered = true
               WHERE user_id = %s""",
            (new.enabled, new.address, new.host, new.port, new.username, password, user_id),
        )
        return _view(_row(conn, user_id))


@router.delete("/api/check-in-email")
def remove_settings(user_id: UserId) -> EmailSettings:
    """Forget the email account, password included. The answered offer stays answered."""
    with connect() as conn:
        _row(conn, user_id)
        conn.execute(
            """UPDATE check_in_email SET enabled = false, address = NULL, host = NULL,
                      port = NULL, username = NULL, password_encrypted = NULL
               WHERE user_id = %s""",
            (user_id,),
        )
        return _view(_row(conn, user_id))


@router.post("/api/check-in-email/offer-answered")
def answer_offer(user_id: UserId) -> EmailSettings:
    with connect() as conn:
        _row(conn, user_id)
        conn.execute(
            "UPDATE check_in_email SET offer_answered = true WHERE user_id = %s", (user_id,)
        )
        return _view(_row(conn, user_id))


@router.post("/api/check-in-email/unsubscribe/{token}")
def unsubscribe(token: str, user_id: UserId) -> EmailSettings:
    with connect() as conn:
        row = _row(conn, user_id)
        if not secrets.compare_digest(token, row["unsubscribe_token"]):
            raise HTTPException(404, "This unsubscribe link isn't for this Job Copilot.")
        conn.execute("UPDATE check_in_email SET enabled = false WHERE user_id = %s", (user_id,))
        return _view(_row(conn, user_id))


def _message(row: dict[str, Any], body: str) -> EmailMessage:
    unsubscribe_url = f"{app_url()}/unsubscribe/{row['unsubscribe_token']}"
    message = EmailMessage()
    message["From"] = message["To"] = row["address"]
    message["Subject"] = SUBJECT
    message["List-Unsubscribe"] = f"<{unsubscribe_url}>"
    message.set_content(
        f"{body}\n\n"
        "The link opens Job Copilot on your own computer, so start Job Copilot first.\n\n"
        f"To stop these emails: {unsubscribe_url}\n"
    )
    return message


def smtp_send(row: dict[str, Any], message: EmailMessage) -> None:
    """Send through the person's own account, always encrypted."""
    fernet = _fernet()
    if fernet is None:
        raise RuntimeError(NO_KEY)
    password = fernet.decrypt(row["password_encrypted"]).decode()
    context = ssl.create_default_context()
    if row["port"] == SSL_PORT:
        with smtplib.SMTP_SSL(row["host"], row["port"], timeout=30, context=context) as smtp:
            smtp.login(row["username"], password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(row["host"], row["port"], timeout=30) as smtp:
            smtp.starttls(context=context)
            smtp.login(row["username"], password)
            smtp.send_message(message)


def _ready(row: dict[str, Any]) -> bool:
    return bool(row["address"] and row["host"] and row["port"] and row["password_encrypted"])


@router.post("/api/check-in-email/test")
def send_test(user_id: UserId) -> EmailSettings:
    with connect() as conn:
        row = _row(conn, user_id)
    if not _ready(row):
        raise HTTPException(422, "Save your email settings, password included, first.")
    try:
        smtp_send(row, _message(row, "This is a test. Check-in emails will look like this."))
    except (OSError, smtplib.SMTPException, InvalidToken, RuntimeError) as error:
        # Only the kind of failure: the server's reply could echo the username.
        raise HTTPException(
            502,
            f"The test email couldn't be sent ({type(error).__name__}). Check the host, port, "
            "username and password. Gmail and Outlook need an app password.",
        ) from error
    return get_settings(user_id)


def send_due(user_id: UUID, now: datetime) -> bool:
    """Send one email covering every Application due a Check-in that hasn't been in one.

    At most one email per EMAIL_EVERY; nothing is marked as emailed unless it went.
    """
    with connect() as conn:
        row = conn.execute("SELECT * FROM check_in_email WHERE user_id = %s", (user_id,)).fetchone()
        if row is None or not row["enabled"] or not _ready(row) or _fernet() is None:
            return False
        if row["last_sent_at"] and now - row["last_sent_at"] < EMAIL_EVERY:
            return False
        due = [
            r["id"]
            for r in conn.execute(
                """SELECT id FROM applications
                   WHERE user_id = %s AND outcome IS NULL AND check_in_emailed_at IS NULL
                     AND submitted_at < %s""",
                (user_id, now - timedelta(days=CHECK_IN_DAYS)),
            ).fetchall()
        ]
    if not due:
        return False
    count = f"{len(due)} Application{'s' if len(due) > 1 else ''} you Submitted"
    smtp_send(
        row,
        _message(
            row,
            f"{count} more than {CHECK_IN_DAYS} days ago "
            f"{'have' if len(due) > 1 else 'has'} no Outcome yet. "
            f"Report {'them' if len(due) > 1 else 'it'} here: {app_url()}/#check-in",
        ),
    )
    with connect() as conn:
        conn.execute(
            "UPDATE applications SET check_in_emailed_at = %s WHERE user_id = %s AND id = ANY(%s)",
            (now, user_id, due),
        )
        conn.execute(
            "UPDATE check_in_email SET last_sent_at = %s WHERE user_id = %s", (now, user_id)
        )
    return True
