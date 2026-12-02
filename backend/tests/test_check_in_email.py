"""Check-in email: opt-in, to the person's own address through their own SMTP, weekly at most."""

import smtplib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from job_copilot import check_in_email
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB
from tests.test_funnel import match

PASSWORD = "invented-app-password"
SETTINGS = {
    "enabled": True,
    "address": "person@example.com",
    "host": "smtp.example.com",
    "port": 587,
    "username": "person@example.com",
    "password": PASSWORD,
}


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHECK_IN_EMAIL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("WEB_PORT", "8765")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[EmailMessage]:
    """Stands in for the SMTP server, recording each email."""
    outbox: list[EmailMessage] = []
    monkeypatch.setattr(
        check_in_email, "smtp_send", lambda account, message: outbox.append(message)
    )
    return outbox


def send_due(now: datetime) -> bool:
    return check_in_email.send_due(SEEDED_USER_ID, now)


def body(message: EmailMessage) -> str:
    return str(message.get_content())


def test_settings_keep_the_password_encrypted_and_never_send_it_back(client: TestClient) -> None:
    saved = client.put("/api/check-in-email", json=SETTINGS).json()

    assert saved["password_saved"] and "password" not in saved
    assert PASSWORD not in client.get("/api/check-in-email").text
    with psycopg.connect(TEST_DB) as conn:
        [stored] = conn.execute("SELECT password_encrypted FROM check_in_email").fetchone()  # type: ignore[misc]
    assert PASSWORD.encode() not in bytes(stored)

    # Saving again without a password keeps the one saved.
    kept = client.put("/api/check-in-email", json={**SETTINGS, "password": None}).json()
    assert kept["password_saved"] and kept["enabled"]


def test_it_is_off_by_default_and_needs_the_key_from_env(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = client.get("/api/check-in-email").json()
    assert (settings["enabled"], settings["offer_answered"]) == (False, False)

    monkeypatch.delenv("CHECK_IN_EMAIL_KEY")
    assert client.get("/api/check-in-email").json()["key_configured"] is False
    response = client.put("/api/check-in-email", json=SETTINGS)
    assert response.status_code == 409
    assert "CHECK_IN_EMAIL_KEY" in response.json()["detail"]


def test_turning_it_on_needs_a_password_and_one_address(client: TestClient) -> None:
    no_password = client.put("/api/check-in-email", json={**SETTINGS, "password": None})
    assert no_password.status_code == 422
    for many in ("a@example.com, b@example.com", "a,b@example.com", "Me <a@example.com>"):
        two = client.put("/api/check-in-email", json={**SETTINGS, "address": many})
        assert two.status_code == 422, many


def test_a_refused_request_never_echoes_the_password(client: TestClient) -> None:
    refused = client.put("/api/check-in-email", json={**SETTINGS, "port": "not a port"})

    assert refused.status_code == 422
    assert PASSWORD not in refused.text and "person@example.com" not in refused.text


def test_one_weekly_email_to_the_person_names_no_jobs_and_covers_each_application_once(
    client: TestClient, sent: list[EmailMessage]
) -> None:
    client.put("/api/check-in-email", json=SETTINGS)
    match(submitted_days_ago=20, title="Secret Title Engineer")
    match(submitted_days_ago=16)
    match(submitted_days_ago=3)
    match(submitted_days_ago=30, outcome="rejected")
    now = datetime.now(UTC)

    assert send_due(now)

    [email] = sent
    assert email["To"] == email["From"] == "person@example.com"
    assert email["Subject"] == "Job Copilot: did you hear back?"
    assert "2 Applications you Submitted over 14 days ago have no Outcome yet" in body(email)
    assert "http://localhost:8765/#check-in" in body(email)
    assert "Secret Title Engineer" not in email.as_string()
    assert "Example Labs" not in email.as_string()
    token = client.get("/api/check-in-email")  # The token itself is never shown in settings.
    assert "unsubscribe_token" not in token.json()
    assert "/unsubscribe/" in body(email)

    # Nothing more within the week, even when another becomes due.
    match(submitted_days_ago=15)
    assert not send_due(now + timedelta(days=6))
    # After it, only the one not emailed yet: each Application gets one reminder.
    # A run a few minutes earlier than last week's still sends.
    assert send_due(now + timedelta(days=7, minutes=-5))
    assert "1 Application you Submitted over 14 days ago has no Outcome yet" in body(sent[1])


def test_nothing_is_sent_when_off_or_unsubscribed(
    client: TestClient, sent: list[EmailMessage]
) -> None:
    match(submitted_days_ago=20)
    assert not send_due(datetime.now(UTC))

    client.put("/api/check-in-email", json=SETTINGS)
    now = datetime.now(UTC)
    assert send_due(now)
    match(submitted_days_ago=20)
    link = body(sent[0]).split("/unsubscribe/")[1].split()[0]
    assert client.post("/api/check-in-email/unsubscribe/not-the-token").status_code == 404
    assert client.post("/api/check-in-email/unsubscribe/%C3%A9t%C3%A9").status_code == 404
    assert client.post(f"/api/check-in-email/unsubscribe/{link}").json()["enabled"] is False
    assert not send_due(now + timedelta(days=8))


def test_a_failed_send_marks_nothing_so_it_tries_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.put("/api/check-in-email", json=SETTINGS)
    match(submitted_days_ago=20)

    def refuse(account: Any, message: EmailMessage) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials for person@example.com")

    monkeypatch.setattr(check_in_email, "smtp_send", refuse)
    with pytest.raises(smtplib.SMTPAuthenticationError):
        send_due(datetime.now(UTC))
    assert client.get("/api/check-in-email").json()["last_sent_at"] is None

    test = client.post("/api/check-in-email/test")
    assert test.status_code == 502
    assert "person@example.com" not in test.text and "app password" in test.json()["detail"]


def test_a_test_email_goes_to_the_person(client: TestClient, sent: list[EmailMessage]) -> None:
    assert client.post("/api/check-in-email/test").status_code == 422
    client.put("/api/check-in-email", json={**SETTINGS, "enabled": False})

    assert client.post("/api/check-in-email/test").status_code == 200
    assert sent[0]["To"] == "person@example.com" and "test" in body(sent[0])


def test_removing_settings_forgets_the_account_but_keeps_the_answered_offer(
    client: TestClient,
) -> None:
    client.put("/api/check-in-email", json=SETTINGS)

    removed = client.delete("/api/check-in-email").json()

    assert (removed["enabled"], removed["password_saved"], removed["address"]) == (
        False,
        False,
        None,
    )
    assert removed["offer_answered"] is True


def test_no_thanks_answers_the_offer_for_good(client: TestClient) -> None:
    assert client.post("/api/check-in-email/offer-answered").json()["offer_answered"] is True
    assert client.get("/api/check-in-email").json()["enabled"] is False


def test_smtp_is_always_encrypted(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeSmtp:
        def __init__(self, host: str, port: int, **kwargs: Any) -> None:
            calls.append(f"connect {port}")

        def __enter__(self) -> "FakeSmtp":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def starttls(self, **kwargs: Any) -> None:
            calls.append("starttls")

        def login(self, username: str, password: str) -> None:
            calls.append(f"login {password}")

        def send_message(self, message: EmailMessage) -> None:
            calls.append("send")

    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)
    key = Fernet.generate_key()
    monkeypatch.setenv("CHECK_IN_EMAIL_KEY", key.decode())
    account = check_in_email.Account(
        enabled=True,
        address="person@example.com",
        host="smtp.example.com",
        port=587,
        username="u",
        password_encrypted=Fernet(key).encrypt(b"pw"),
        unsubscribe_token="t",
        offer_answered=True,
        last_sent_at=None,
    )

    check_in_email.smtp_send(account, EmailMessage())
    check_in_email.smtp_send(replace(account, port=465), EmailMessage())

    assert calls == [
        "connect 587",
        "starttls",
        "login pw",
        "send",
        "connect 465",
        "login pw",
        "send",
    ]


def test_a_changed_key_says_to_type_the_password_again_and_sends_nothing(
    client: TestClient, sent: list[EmailMessage], monkeypatch: pytest.MonkeyPatch
) -> None:
    client.put("/api/check-in-email", json=SETTINGS)
    match(submitted_days_ago=20)
    monkeypatch.setenv("CHECK_IN_EMAIL_KEY", Fernet.generate_key().decode())

    settings = client.get("/api/check-in-email").json()
    assert (settings["password_saved"], settings["password_readable"]) == (True, False)
    assert not send_due(datetime.now(UTC)) and sent == []
    kept = client.put("/api/check-in-email", json={**SETTINGS, "password": None})
    assert kept.status_code == 422 and "CHECK_IN_EMAIL_KEY changed" in kept.json()["detail"]

    assert client.put("/api/check-in-email", json=SETTINGS).json()["password_readable"] is True
    assert send_due(datetime.now(UTC))
