"""The Filter's free Fallback List past Groq and Cloudflare: models whose terms allow training,
so they get posting text only, with recruiter contact details stripped."""

from pathlib import Path
from typing import Any

import psycopg
import pytest

from job_copilot import eval_runs, gateway, model_rules
from job_copilot.db import SEEDED_USER_ID
from job_copilot.gateway import NotEligible
from job_copilot.model_rules import DataClass
from tests.conftest import TEST_DB, FakeProvider

GROQ_POSTING, CLOUDFLARE_POSTING = model_rules.GROQ_POSTING, model_rules.CLOUDFLARE_POSTING
TRAIN_ALLOWED = (
    model_rules.GEMINI_POSTING,
    model_rules.OPENROUTER_POSTING,
    model_rules.MISTRAL_POSTING,
)
KEYS = {m: gateway.PROVIDER_KEYS[m.split("/", 1)[0]][0] for m in TRAIN_ALLOWED}
POSTING = (
    "Applied AI Engineer at Example Labs. Remote. Pay 120000 - 150000 USD a year, "
    "or 120 000 - 150 000 EUR, ₹1500000000 or 2500000000 INR. "
    "Questions to sam.recruiter@example.com, +1 (555) 010-0100, "
    "555-010-0199, +44 20 7946 0958, 9876543210 or 9123456780 NOW, 07700 900123, "
    "LinkedIn.com/in/Sam-Case or https://www.linkedin.com/in/sam-example. "
    "Our code: github.com/example-labs."
)
CONTACTS = [
    "sam.recruiter@example.com",
    "555) 010-0100",
    "555-010-0199",
    "7946 0958",
    "9876543210",
    "9123456780",
    "linkedin.com/in/sam-example",
    "07700 900123",
    "Sam-Case",
]


def ask(data_class: DataClass = DataClass.POSTING, models: Any = None) -> str:
    return gateway.complete_first(
        user_id=SEEDED_USER_ID,
        models=models or model_rules.POSTING_MODELS,
        data_class=data_class,
        step="filter",
        messages=[{"role": "user", "content": POSTING}],
        max_output_tokens=100,
    ).model


def only_keys(monkeypatch: pytest.MonkeyPatch, *models: str) -> None:
    """Groq and Cloudflare have no keys; of the train-allowed models, only these do."""
    monkeypatch.delenv("GROQ_API_KEY")
    for model, key in KEYS.items():
        if model in models:
            monkeypatch.setenv(key, f"test-{key.lower()}")


def test_the_filters_fallback_list_matches_the_spec() -> None:
    assert model_rules.POSTING_MODELS == (GROQ_POSTING, CLOUDFLARE_POSTING, *TRAIN_ALLOWED)


@pytest.mark.parametrize("model", TRAIN_ALLOWED)
def test_a_provider_without_its_key_is_skipped(
    model: str, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_keys(monkeypatch, model)

    assert ask() == model
    assert [r["model"] for r in provider.received] == [model]


def test_with_no_key_at_all_nothing_is_sent(
    provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_keys(monkeypatch)

    with pytest.raises(gateway.ModelUnavailable):
        ask()
    assert provider.received == []


@pytest.mark.parametrize("model", TRAIN_ALLOWED)
def test_models_that_may_train_get_posting_text_without_contact_details(
    model: str, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_keys(monkeypatch, model)

    ask()

    sent = provider.received[0]["messages"][0]["content"]
    assert [c for c in CONTACTS if c in sent] == []
    # What the Filter needs stays: the role, where it's worked and the pay.
    pay = ("120000 - 150000", "120 000 - 150 000", "₹1500000000", "2500000000 INR")
    for kept in ("Applied AI Engineer", "Remote", "github.com/example-labs", *pay):
        assert kept in sent


def test_groq_still_gets_the_whole_posting(provider: FakeProvider) -> None:
    assert ask() == GROQ_POSTING
    assert provider.received[0]["messages"][0]["content"] == POSTING


@pytest.mark.parametrize("model", TRAIN_ALLOWED)
def test_models_that_may_train_never_receive_personal_data(
    model: str, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_keys(monkeypatch, model)

    with pytest.raises(NotEligible):
        ask(DataClass.PERSONAL, (model,))
    with pytest.raises(NotEligible):
        ask(DataClass.PERSONAL, (*model_rules.PERSONAL_MODELS, model))
    assert provider.received == []


@pytest.mark.parametrize("model", TRAIN_ALLOWED)
def test_one_cant_be_put_first_on_a_personal_data_step(
    model: str, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_keys(monkeypatch, model)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO step_models (user_id, step, model) VALUES (%s, 'rating', %s)",
            (SEEDED_USER_ID, model),
        )

    with pytest.raises(NotEligible):
        gateway.complete_first(
            user_id=SEEDED_USER_ID,
            models=model_rules.PERSONAL_MODELS,
            data_class=DataClass.PERSONAL,
            step="rating",
            messages=[{"role": "user", "content": "hello"}],
            max_output_tokens=100,
        )
    assert provider.received == []


def test_every_model_that_may_train_takes_posting_text_only() -> None:
    # A privacy guard over the gateway's model declarations, so it reads them directly.
    for model, rule in model_rules.MODELS.items():
        if rule.may_train:
            assert rule.data_classes == {DataClass.POSTING}, model


def test_openrouter_uses_one_pinned_free_model_never_a_router_or_a_paid_one() -> None:
    # Its free hosts all train, so a "deny data collection" setting would leave none to answer.
    options = gateway.provider_options(model_rules.OPENROUTER_POSTING)
    assert "extra_body" not in options
    # It reasons at length, so it reasons less, with room to answer.
    assert options["reasoning_effort"] == "low"
    assert options["max_tokens"] >= 4000
    assert model_rules.OPENROUTER_POSTING.endswith(":free")
    assert "openrouter/free" not in model_rules.OPENROUTER_POSTING


def test_a_weekly_filter_challenger_runs_gemini_on_the_filter_cases_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cases = tmp_path / "cases.json"
    cases.write_text(
        '{"cases": [{"id": "f1", "area": "filter", "posting": "p", "expect": {"passes": true}},'
        ' {"id": "r1", "area": "scoring", "posting": "p", "expect": {"band": "high"}}]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        eval_runs, "CHALLENGERS", (gateway.Challenger("filter", model_rules.GEMINI_POSTING),)
    )

    eval_runs.start(SEEDED_USER_ID, eval_runs.CHALLENGERS[0], cases_file=cases)
    assert queued_filter_cases() == []

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    eval_runs.start(SEEDED_USER_ID, eval_runs.CHALLENGERS[0], cases_file=cases)
    assert queued_filter_cases() == ["f1"]


def queued_filter_cases() -> list[str]:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        rows = conn.execute(
            """SELECT j.payload ->> 'case_id' FROM jobs j
               JOIN eval_runs r ON r.id = (j.payload ->> 'run_id')::bigint
               WHERE r.challenger_step = 'filter' AND r.challenger_model = %s""",
            (model_rules.GEMINI_POSTING,),
        ).fetchall()
    return [row[0] for row in rows]


def test_gemini_is_the_filters_weekly_challenger() -> None:
    assert gateway.Challenger("filter", model_rules.GEMINI_POSTING) in eval_runs.CHALLENGERS
    assert "filter" in eval_runs.CHALLENGER_STEPS


def test_an_empty_answer_moves_to_the_next_model(
    provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    # A reasoning model that spends every output token answers with nothing.
    provider.answers[GROQ_POSTING] = "  "

    assert ask() == model_rules.GEMINI_POSTING
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        counted = conn.execute(
            "SELECT count(*) FROM model_calls WHERE model = %s", (GROQ_POSTING,)
        ).fetchone()
    # Its tokens were still used, so the call is still counted.
    assert counted == (1,)
