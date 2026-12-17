"""The gateway's cost estimate for planned calls on a Model step, set up by keys and caps."""

from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import gateway, model_rules
from job_copilot.db import EVAL_USER_ID, SEEDED_USER_ID
from tests.conftest import TEST_DB

# Two planned calls: the request's characters and the answer's expected tokens.
CALLS = [(3000, 400), (6000, 800)]


def estimate() -> gateway.Estimate:
    return gateway.estimate(SEEDED_USER_ID, "rescore", CALLS)


def spend_all_but(usd: str) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO model_calls (user_id, model, step, input_tokens, output_tokens, cost_usd)
               SELECT id, 'seed', 'seed', 0, 0, monthly_cap_usd - %s FROM users WHERE id = %s""",
            (usd, SEEDED_USER_ID),
        )


def test_with_room_under_the_cap_the_paid_model_is_named_at_its_price() -> None:
    found = estimate()

    assert found.model == model_rules.HAIKU and found.cost_usd > 0 and found.free is False


def test_without_the_paid_key_the_free_model_is_named_at_no_cost(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    client.put("/api/model-settings/groq-zdr", json={"confirmed": True})

    found = estimate()

    assert (found.model, found.cost_usd, found.free) == (
        model_rules.GROQ_PERSONAL,
        Decimal(0),
        True,
    )


def test_a_paid_model_is_named_only_if_every_call_fits_under_the_cap(
    client: TestClient,
) -> None:
    client.put("/api/model-settings/groq-zdr", json={"confirmed": True})
    spend_all_but("0.0001")

    found = estimate()

    assert (found.model, found.cost_usd, found.free) == (
        model_rules.GROQ_PERSONAL,
        Decimal(0),
        True,
    )


def test_an_approved_model_comes_first(client: TestClient) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO step_models (user_id, step, model) VALUES (%s, 'rating', %s)",
            (SEEDED_USER_ID, model_rules.SONNET),
        )

    assert estimate().model == model_rules.SONNET


def test_a_challenger_set_for_the_step_is_named_alone() -> None:
    with gateway.challenging(gateway.Challenger("rating", model_rules.SONNET)):
        found = estimate()

    assert found.model == model_rules.SONNET and found.cost_usd > 0


def test_with_no_model_set_up_none_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name)

    found = estimate()

    assert (found.model, found.free) == (None, False)


def test_an_eval_estimate_is_held_to_the_eval_runs_cap_as_its_call_is(client: TestClient) -> None:
    client.put("/api/model-settings/groq-zdr", json={"confirmed": True})
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        # Almost nothing left under the Eval Runs cap. The owner's Monthly cap counts this
        # spending too, and still has room, being higher.
        conn.execute(
            """INSERT INTO model_calls (user_id, model, step, input_tokens, output_tokens, cost_usd)
               SELECT id, 'seed', 'seed', 0, 0, monthly_cap_usd - 0.0001 FROM users
               WHERE id = %s""",
            (EVAL_USER_ID,),
        )

    found = gateway.estimate(EVAL_USER_ID, "rescore", CALLS)

    assert (found.model, found.cost_usd, found.free) == (
        model_rules.GROQ_PERSONAL,
        Decimal(0),
        True,
    )
    # The owner's own estimate still names the paid model.
    assert estimate().model == model_rules.HAIKU
