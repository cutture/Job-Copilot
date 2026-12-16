"""Spending against the monthly cap, evals included. Only model providers are faked."""

from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import gateway
from job_copilot.api import app
from job_copilot.db import EVAL_USER_ID, SEEDED_USER_ID
from job_copilot.deletion import EVAL_LEDGER_DELETED, EVAL_LEDGER_KEPT, LEDGER_NOTE, ZDR_RESET
from job_copilot.gateway import CapReached
from job_copilot.model_rules import DataClass
from tests.conftest import TEST_DB, FakeProvider
from tests.test_deletion import as_other_person, ready_application

HAIKU = "anthropic/claude-haiku-5-5"
LAST_MONTH = "date_trunc('month', now()) - interval '1 day'"


def spend(amount: str, user: UUID = SEEDED_USER_ID, when: str = "now()") -> None:
    # Ledger entries are made by paid calls; seeding them sets a month's spending directly,
    # including months before this one, which no call made now could record.
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            f"""INSERT INTO model_calls
                (user_id, model, step, input_tokens, output_tokens, cost_usd, created_at)
                VALUES (%s, 'seed', 'seed', 0, 0, %s, {when})""",
            (user, Decimal(amount)),
        )


def ask(user: UUID) -> Any:
    return gateway.complete(
        user_id=user,
        model=HAIKU,
        data_class=DataClass.POSTING,
        step="test",
        messages=[{"role": "user", "content": "hello"}],
        max_output_tokens=100,
    )


def spending(client: TestClient) -> Any:
    response = client.get("/api/spending")
    assert response.status_code == 200
    return response.json()


def test_this_months_spending_includes_evals_against_the_cap(client: TestClient) -> None:
    spend("2.50")
    spend("1.25", EVAL_USER_ID)

    shown = spending(client)

    assert Decimal(shown["spent_usd"]) == Decimal("3.75")
    assert Decimal(shown["evals_usd"]) == Decimal("1.25")
    assert Decimal(shown["cap_usd"]) == Decimal("10")
    assert Decimal(shown["eval_cap_usd"]) == Decimal("3")
    assert (shown["level"], shown["warning"]) == ("ok", None)


def test_spending_shows_by_month_and_last_months_doesnt_count_now(client: TestClient) -> None:
    spend("4.00", when="date_trunc('month', now()) - interval '10 days'")
    spend("0.50", EVAL_USER_ID, when="date_trunc('month', now()) - interval '10 days'")
    spend("1.00")

    shown = spending(client)

    assert Decimal(shown["spent_usd"]) == Decimal("1.00")
    this, last = shown["months"][:2]
    assert (Decimal(this["spent_usd"]), Decimal(this["evals_usd"])) == (Decimal(1), Decimal(0))
    assert (Decimal(last["spent_usd"]), Decimal(last["evals_usd"])) == (
        Decimal("4.50"),
        Decimal("0.50"),
    )
    assert last["month"] < this["month"]


@pytest.mark.parametrize(
    ("amount", "level", "warning"),
    [
        ("7.99", "ok", None),
        ("8.00", "warning", "You've used 80% of this month's $10.00 cap"),
        ("10.00", "reached", "You've reached this month's $10.00 cap"),
    ],
)
def test_warnings_show_at_80_percent_and_at_the_cap(
    client: TestClient, amount: str, level: str, warning: str | None
) -> None:
    spend(amount)

    shown = spending(client)

    assert shown["level"] == level
    assert shown["warning"] == warning or warning in (shown["warning"] or "")


def test_the_owners_cap_counts_eval_spending(provider: FakeProvider) -> None:
    spend("7.50")
    spend("2.50", EVAL_USER_ID)

    with pytest.raises(CapReached):
        ask(SEEDED_USER_ID)

    assert provider.received == []


def test_evals_stop_at_the_owners_cap_even_under_their_own(provider: FakeProvider) -> None:
    spend("9.80")
    spend("0.20", EVAL_USER_ID)

    with pytest.raises(CapReached):
        ask(EVAL_USER_ID)


def test_the_cap_can_be_changed_within_limits(client: TestClient, provider: FakeProvider) -> None:
    spend("10.00")
    try:
        assert client.put("/api/spending/cap", json={"monthly_cap_usd": 20}).status_code == 200
        assert Decimal(spending(client)["cap_usd"]) == 20
        ask(SEEDED_USER_ID)
        for bad in (0, -5, 1001, "lots"):
            assert client.put("/api/spending/cap", json={"monthly_cap_usd": bad}).status_code == 422
    finally:
        client.put("/api/spending/cap", json={"monthly_cap_usd": 10})


def test_another_persons_spending_isnt_shown(client: TestClient) -> None:
    spend("6.00")
    try:
        as_other_person()
        shown = spending(client)
        assert Decimal(shown["spent_usd"]) == 0
        assert Decimal(shown["evals_usd"]) == 0
    finally:
        app.dependency_overrides.clear()


def test_delete_everything_keeps_eval_spending_unless_eval_runs_go_too(
    client: TestClient,
) -> None:
    spend("2.00")
    spend("1.00", EVAL_USER_ID)

    kept = client.post("/api/delete-everything", json={"confirm": "DELETE"}).json()

    assert Decimal(spending(client)["spent_usd"]) == Decimal("3.00")
    assert kept["notes"] == [f"{LEDGER_NOTE} {EVAL_LEDGER_KEPT}"]
    assert "Eval Runs' spending stays with the Eval Runs." in EVAL_LEDGER_KEPT

    gone = client.post(
        "/api/delete-everything", json={"confirm": "DELETE", "include_eval_runs": True}
    ).json()

    # Eval Runs' spending goes with them, as before; the person's own still counts.
    assert Decimal(spending(client)["spent_usd"]) == Decimal("2.00")
    assert gone["notes"] == [f"{LEDGER_NOTE} {EVAL_LEDGER_DELETED}"]
    assert "so it no longer counts" in EVAL_LEDGER_DELETED
    assert "still counts towards your Monthly cap" in LEDGER_NOTE


def test_delete_everything_keeps_this_months_cost_unlinked_and_resets_the_model_settings(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
    ready_application(client, provider)
    spend("2.00")
    spend("4.00", when=LAST_MONTH)
    try:
        assert client.put("/api/spending/cap", json={"monthly_cap_usd": "25.00"}).status_code == 200
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute(
                """UPDATE users SET groq_zdr_confirmed = true,
                       paid_unavailable_until = now() + interval '1 day',
                       paid_unavailable_reason = 'x'
                   WHERE id = %s""",
                (SEEDED_USER_ID,),
            )
            linked = conn.execute(
                """SELECT count(*) FROM model_calls WHERE user_id = %s
                   AND application_id IS NOT NULL AND trace_id IS NOT NULL""",
                (SEEDED_USER_ID,),
            ).fetchone()
        assert linked is not None and linked[0] > 0
        before = Decimal(spending(client)["spent_usd"])

        report = client.post("/api/delete-everything", json={"confirm": "DELETE"}).json()

        assert Decimal(spending(client)["spent_usd"]) == before
        assert report["notes"] == [LEDGER_NOTE, ZDR_RESET]
        assert "confirm it again in Settings" in ZDR_RESET
        with psycopg.connect(TEST_DB) as conn:
            ledger = conn.execute(
                """SELECT count(*) AS kept, count(application_id) AS applications,
                          count(trace_id) AS traces,
                          count(*) FILTER (WHERE created_at < date_trunc('month', now())) AS earlier
                   FROM model_calls WHERE user_id = %s""",
                (SEEDED_USER_ID,),
            ).fetchone()
            settings = conn.execute(
                """SELECT monthly_cap_usd, groq_zdr_confirmed, paid_unavailable_until,
                          paid_unavailable_reason FROM users WHERE id = %s""",
                (SEEDED_USER_ID,),
            ).fetchone()
        assert ledger is not None and ledger[0] > 0
        assert ledger[1:] == (0, 0, 0)
        assert settings == (Decimal("25.00"), False, None, None)
    finally:
        client.put("/api/spending/cap", json={"monthly_cap_usd": 10})


def test_at_the_cap_the_warning_says_free_models_take_over(client: TestClient) -> None:
    spend("10.00")

    warning = spending(client)["warning"]

    assert "free fallback models whose policy says they don't train on your data" in warning
    assert "labelled with" in warning
    assert "stops" not in warning
