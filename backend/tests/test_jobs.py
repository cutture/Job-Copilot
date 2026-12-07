"""Queued work names its kind from one list, and is added in one way."""

from typing import get_args

from job_copilot import jobs, worker
from job_copilot.db import SEEDED_USER_ID, connect


def test_every_kind_has_a_handler_and_states_the_steps_it_waits_on() -> None:
    kinds = set(get_args(jobs.JobKind))
    assert set(worker.HANDLERS) == kinds
    assert set(jobs.STEPS_OF) == kinds


def test_queued_work_waits_in_order_with_its_payload() -> None:
    with connect() as conn:
        jobs.queue(conn, SEEDED_USER_ID, "search", {"search_id": 1}, {"search_id": 2})
        rows = conn.execute(
            "SELECT kind, payload FROM jobs WHERE user_id = %s ORDER BY id", (SEEDED_USER_ID,)
        ).fetchall()
    assert [(r["kind"], r["payload"]) for r in rows] == [
        ("search", {"search_id": 1}),
        ("search", {"search_id": 2}),
    ]
