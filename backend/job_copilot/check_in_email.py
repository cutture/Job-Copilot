"""Check-in email: an opt-in weekly reminder, through the person's own SMTP account, about
Submitted Applications with no Outcome. It goes only to their own address, names no employers or
Job Postings, and the app never reads a mailbox.
"""

import logging
import os
import re
import secrets
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr, field_validator

from job_copilot.db import UserId, connect
from job_copilot.funnel import CHECK_IN_DAYS

router = APIRouter()
log = logging.getLogger(__name__)

# At most one Check-in email this often. The worker checks once a day, so an hour's slack keeps a
# run a little earlier than last week's from waiting another day.
EMAIL_EVERY = timedelta(days=7) - timedelta(hours=1)
# 465 is SMTP over SSL; any other port must upgrade with STARTTLS. Plain SMTP is never used.
SSL_PORT = 465
SUBJECT = "Job Copilot: did you hear back?"
NO_KEY = (
    "Check-in emails need CHECK_IN_EMAIL_KEY in your .env file, to encrypt your email password. "
    ".env.example shows how to make one."
)
UNREADABLE = (
    "Your saved email password can't be read, probably because CHECK_IN_EMAIL_KEY changed. "
    "Type it again and save."
)
# One address only: no lists, names or angle brackets, so email can only go to the person.
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _fernet() -> Fernet | None:
    """None without a usable key in .env."""
    try:
        return Fernet(os.environ.get("CHECK_IN_EMAIL_KEY", "").encode())
    except ValueError:
        return None


def app_url() -> str:
    return f"http://localhost:{os.environ.get('WEB_PORT', '8765')}"


@dataclass(frozen=True)
class Account:
    """The person's saved SMTP account, as stored."""

    enabled: bool
    address: str | None
    host: str | None
    port: int | None
    username: str | None
    password_encrypted: bytes | None
    unsubscribe_token: str
    offer_answered: bool
    last_sent_at: datetime | None

    @classmethod
    def of(cls, row: dict[str, Any]) -> "Account":
        encrypted = row["password_encrypted"]
        fields = {name: row[name] for name in cls.__dataclass_fields__}
        return cls(**fields | {"password_encrypted": bytes(encrypted) if encrypted else None})

    def password(self) -> str | None:
        """None when there's no password, or it can't be read with today's key."""
        fernet = _fernet()
        if fernet is None or self.password_encrypted is None:
            return None
        try:
            return fernet.decrypt(self.password_encrypted).decode()
        except InvalidToken:
            return None

    def ready(self) -> bool:
        return bool(self.address and self.host and self.port and self.password() is not None)


class EmailSettings(BaseModel):
    key_configured: bool
    enabled: bool
    address: str | None
    host: str | None
    port: int | None
    username: str | None
    # The password itself never leaves the server.
    password_saved: bool
    # False when a saved password no longer decrypts, as after the key changes.
    password_readable: bool
    offer_answered: bool
    last_sent_at: datetime | None


class NewSettings(BaseModel):
    enabled: bool
    address: str
    host: str
    port: int
    username: str
    # None keeps the saved password.
    password: SecretStr | None = None

    @field_validator("address")
    @classmethod
    def _one_address(cls, value: str) -> str:
        if not ADDRESS.fullmatch(value.strip()):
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


def _account(conn: Any, user_id: UUID) -> Account:
    """The person's row, made on first use so the unsubscribe token always exists."""
    conn.execute(
        """INSERT INTO check_in_email (user_id, unsubscribe_token) VALUES (%s, %s)
           ON CONFLICT DO NOTHING""",
        (user_id, secrets.token_urlsafe(32)),
    )
    return Account.of(
        conn.execute("SELECT * FROM check_in_email WHERE user_id = %s", (user_id,)).fetchone()
    )


def _update(user_id: UUID, sql: str, values: tuple[Any, ...] = ()) -> EmailSettings:
    """Apply one change to the person's row and return what Settings shows."""
    with connect() as conn:
        _account(conn, user_id)
        conn.execute(f"UPDATE check_in_email SET {sql} WHERE user_id = %s", (*values, user_id))
        return _view(_account(conn, user_id))


def _view(account: Account) -> EmailSettings:
    return EmailSettings(
        key_configured=_fernet() is not None,
        enabled=account.enabled,
        address=account.address,
        host=account.host,
        port=account.port,
        username=account.username,
        password_saved=account.password_encrypted is not None,
        password_readable=account.password() is not None,
        offer_answered=account.offer_answered,
        last_sent_at=account.last_sent_at,
    )


@router.get("/api/check-in-email")
def get_settings(user_id: UserId) -> EmailSettings:
    with connect() as conn:
        return _view(_account(conn, user_id))


@router.put("/api/check-in-email")
def save_settings(new: NewSettings, user_id: UserId) -> EmailSettings:
    fernet = _fernet()
    if fernet is None:
        raise HTTPException(409, NO_KEY)
    with connect() as conn:
        account = _account(conn, user_id)
    password: bytes | None
    if new.password:
        password = fernet.encrypt(new.password.get_secret_value().encode())
    elif account.password_encrypted is not None and account.password() is None:
        raise HTTPException(422, UNREADABLE)
    else:
        password = account.password_encrypted
    if new.enabled and password is None:
        raise HTTPException(422, "Enter your email password to turn Check-in emails on.")
    return _update(
        user_id,
        """enabled = %s, address = %s, host = %s, port = %s, username = %s,
           password_encrypted = %s, offer_answered = true""",
        (new.enabled, new.address, new.host, new.port, new.username, password),
    )


@router.delete("/api/check-in-email")
def remove_settings(user_id: UserId) -> EmailSettings:
    """Forget the email account, password included. The answered offer stays answered."""
    return _update(
        user_id,
        """enabled = false, address = NULL, host = NULL, port = NULL, username = NULL,
           password_encrypted = NULL""",
    )


@router.post("/api/check-in-email/offer-answered")
def answer_offer(user_id: UserId) -> EmailSettings:
    return _update(user_id, "offer_answered = true")


@router.post("/api/check-in-email/unsubscribe/{token}")
def unsubscribe(token: str, user_id: UserId) -> EmailSettings:
    with connect() as conn:
        account = _account(conn, user_id)
    if not secrets.compare_digest(token.encode(), account.unsubscribe_token.encode()):
        raise HTTPException(
            404,
            "This unsubscribe link isn't for this Job Copilot. "
            "Turn Check-in emails off in Settings instead.",
        )
    return _update(user_id, "enabled = false")


def _message(account: Account, body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = message["To"] = account.address
    message["Subject"] = SUBJECT
    message.set_content(
        f"{body}\n\n"
        "The link opens Job Copilot on your own computer, so start Job Copilot first.\n\n"
        f"To stop these emails: {app_url()}/unsubscribe/{account.unsubscribe_token}\n"
    )
    return message


def smtp_send(account: Account, message: EmailMessage) -> None:
    """Send through the person's own account, always encrypted."""
    password = account.password()
    if password is None or account.host is None or account.port is None:
        raise RuntimeError(UNREADABLE)
    context = ssl.create_default_context()
    smtp: smtplib.SMTP
    if account.port == SSL_PORT:
        smtp = smtplib.SMTP_SSL(account.host, account.port, timeout=30, context=context)
    else:
        smtp = smtplib.SMTP(account.host, account.port, timeout=30)
    with smtp:
        if account.port != SSL_PORT:
            smtp.starttls(context=context)
        smtp.login(account.username or "", password)
        smtp.send_message(message)


@router.post("/api/check-in-email/test")
def send_test(user_id: UserId) -> EmailSettings:
    with connect() as conn:
        account = _account(conn, user_id)
    if account.password_encrypted is not None and account.password() is None:
        raise HTTPException(422, UNREADABLE)
    if not account.ready():
        raise HTTPException(422, "Save your email settings, password included, first.")
    try:
        smtp_send(account, _message(account, "This is a test. Check-in emails look like this."))
    except (OSError, smtplib.SMTPException, RuntimeError) as error:
        # Only the kind of failure: the server's reply could echo the username.
        raise HTTPException(
            502,
            f"The test email couldn't be sent ({type(error).__name__}). Check the host, port, "
            "username and password. Gmail and Outlook need an app password.",
        ) from error
    return get_settings(user_id)


def _reminder(count: int) -> str:
    if count == 1:
        return (
            f"1 Application you Submitted over {CHECK_IN_DAYS} days ago has no Outcome yet. "
            f"Report it here: {app_url()}/#check-in"
        )
    return (
        f"{count} Applications you Submitted over {CHECK_IN_DAYS} days ago have no Outcome yet. "
        f"Report them here: {app_url()}/#check-in"
    )


def send_due(user_id: UUID, now: datetime) -> bool:
    """Send one email covering every Application due a Check-in that hasn't been in one.

    At most one email per EMAIL_EVERY; nothing is marked as emailed unless it went.
    """
    with connect() as conn:
        row = conn.execute("SELECT * FROM check_in_email WHERE user_id = %s", (user_id,)).fetchone()
        account = Account.of(row) if row else None
        if account is None or not account.enabled:
            return False
        if not account.ready():
            log.warning("Check-in email is on but its settings can't be used; nothing sent.")
            return False
        if account.last_sent_at and now - account.last_sent_at < EMAIL_EVERY:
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
    smtp_send(account, _message(account, _reminder(len(due))))
    # ponytail: at-least-once; if this write fails after the send, tomorrow's run sends again.
    # Record the send in the same transaction as a claim if a repeat ever matters.
    with connect() as conn:
        conn.execute(
            "UPDATE applications SET check_in_emailed_at = %s WHERE user_id = %s AND id = ANY(%s)",
            (now, user_id, due),
        )
        conn.execute(
            "UPDATE check_in_email SET last_sent_at = %s WHERE user_id = %s", (now, user_id)
        )
    return True
