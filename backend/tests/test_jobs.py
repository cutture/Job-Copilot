"""Queued work names its kind from one list, and is added in one way."""

from typing import get_args

from job_copilot import jobs, worker


def test_every_kind_has_a_handler_and_states_the_steps_it_waits_on() -> None:
    kinds = set(get_args(jobs.JobKind))
    assert set(worker.HANDLERS) == kinds
    assert set(jobs.STEPS_OF) == kinds
