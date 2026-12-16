"""Each model step's rules live in one record in the gateway, and everything else asks it."""

from typing import Any

import pytest

from job_copilot import eval_runs, evals, gateway, model_rules
from job_copilot.db import SEEDED_USER_ID
from job_copilot.model_rules import DataClass
from job_copilot.model_steps import STEPS
from tests.conftest import FakeProvider


def case(*labels: str) -> dict[str, Any]:
    return {"id": "c", "expect": dict.fromkeys(labels, True)}


@pytest.mark.parametrize("name", STEPS)
def test_a_steps_fallback_list_may_take_its_data(name: str) -> None:
    step = STEPS[name]
    assert step.models
    for model in step.models:
        assert model_rules.eligible(model, step.data_class), model
        # A privacy guard over the gateway's model declarations, so it reads them directly.
        if step.data_class is DataClass.PERSONAL:
            assert not model_rules.MODELS[model].may_train, model


def test_a_challenger_is_tried_only_on_a_step_with_scores_and_data_it_may_take() -> None:
    for challenger in eval_runs.CHALLENGERS:
        step = STEPS[challenger.step]
        assert step.scores
        assert model_rules.eligible(challenger.model, step.data_class)
        if step.must_win_on:
            assert step.must_win_on in step.scores


def test_the_cases_that_reach_each_step_come_from_its_record() -> None:
    filter_case, rating_case, pack_case = case("passes"), case("band"), case("band", "in_pack")
    reached = {
        name: [c for c in (filter_case, rating_case, pack_case) if eval_runs.uses_step(c, name)]
        for name in STEPS
    }
    assert reached == {
        "filter": [filter_case],
        "evidence": [],
        "rating": [rating_case, pack_case],
        "pack": [pack_case],
        "verification": [pack_case],
    }


def test_a_challenger_is_judged_on_its_steps_labels_only() -> None:
    labelled = case("band", "requirements", "in_pack")
    rating = eval_runs.for_challenger(
        labelled, gateway.Challenger("rating", model_rules.GROQ_PERSONAL)
    )
    assert rating["expect"].keys() == {"band", "requirements"}
    pack = eval_runs.for_challenger(labelled, gateway.Challenger("pack", model_rules.GROQ_PERSONAL))
    assert pack == labelled


@pytest.mark.parametrize(
    ("call", "first"), [("filter", model_rules.POSTING_MODELS[0]), ("rescore", model_rules.HAIKU)]
)
def test_a_call_takes_its_fallback_list_and_data_class_from_its_step(
    call: str, first: str, provider: FakeProvider
) -> None:
    answered = gateway.complete_first(
        user_id=SEEDED_USER_ID,
        step=call,
        messages=[{"role": "user", "content": "An invented posting"}],
        max_output_tokens=50,
    )
    assert answered.model == first


def test_a_personal_data_call_cant_be_made_as_posting_data(provider: FakeProvider) -> None:
    with pytest.raises(gateway.NotEligible):
        gateway.complete_first(
            user_id=SEEDED_USER_ID,
            step="rating",
            data_class=DataClass.POSTING,
            models=model_rules.POSTING_MODELS,
            messages=[{"role": "user", "content": "An invented posting"}],
            max_output_tokens=50,
        )
    assert provider.received == []


def test_the_challenger_cli_accepts_a_model_that_may_take_the_steps_data() -> None:
    assert evals.challengeable("filter", model_rules.GEMINI_POSTING)
    assert evals.challengeable("rating", model_rules.SONNET)
    assert not evals.challengeable("rating", model_rules.GEMINI_POSTING)
    assert not evals.challengeable("evidence", model_rules.HAIKU)
