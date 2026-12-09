"""The job queue: its kinds from one list, and its rules, tested on the queue against Postgres."""

from typing import Any, get_args
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from job_copilot import jobs, worker
from job_copilot.db import SEEDED_USER_ID, connect
from tests.conftest import TEST_DB

OWNER = SEEDED_USER_ID


def test_every_kind_has_a_handler_and_states_its_steps_and_record() -> None:
    kinds = set(get_args(jobs.JobKind))
    assert set(worker.HANDLERS) == kinds
    assert set(jobs.STEPS_OF) == kinds
    assert set(jobs.KEY_OF) == kinds


def other_person() -> UUID:
    other = uuid4()
    with connect() as conn:
        conn.execute("INSERT INTO users (id) VALUES (%s) ON CONFLICT DO NOTHING", (other,))
    return other


def queued() -> list[tuple[str, dict[str, Any]]]:
    with connect() as conn:
        rows = conn.execute("SELECT kind, payload FROM jobs ORDER BY id").fetchall()
    return [(row["kind"], row["payload"]) for row in rows]


def posting(n: int) -> dict[str, str]:
    return {"job_posting_id": str(n)}


def test_jobs_are_queued_in_order_and_a_missing_payload_key_is_refused() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, "process_posting", posting(2), posting(1))
    assert queued() == [("process_posting", posting(2)), ("process_posting", posting(1))]

    # A misspelt key would match nothing when the work is dropped or looked for.
    with connect() as conn, pytest.raises(ValueError, match="job_posting_id"):
        jobs.queue(conn, OWNER, "rate_match", {"posting_id": "1"})


def test_dropping_work_for_records_leaves_other_records_and_people_alone() -> None:
    other = other_person()
    with connect() as conn:
        jobs.queue(conn, OWNER, "process_posting", posting(1), posting(2))
        jobs.queue(conn, OWNER, "rate_match", posting(1))
        jobs.queue(conn, OWNER, "generate_pack", {"pack_id": "1"})
        jobs.queue(conn, other, "process_posting", posting(1))

        jobs.drop_for(conn, OWNER, "job_posting_id", [1])

    assert queued() == [
        ("process_posting", posting(2)),
        ("generate_pack", {"pack_id": "1"}),
        ("process_posting", posting(1)),
    ]


def test_dropping_a_kind_leaves_other_kinds_and_people_alone() -> None:
    other = other_person()
    with connect() as conn:
        jobs.queue(conn, OWNER, "extract_evidence", {"resume_version": 1})
        jobs.queue(conn, OWNER, "process_posting", posting(1))
        jobs.queue(conn, other, "extract_evidence", {"resume_version": 1})

        jobs.drop_kind(conn, OWNER, "extract_evidence")

    assert [kind for kind, _ in queued()] == ["process_posting", "extract_evidence"]


def test_it_says_whether_a_kind_or_a_records_work_is_still_queued() -> None:
    other = other_person()
    with connect() as conn:
        jobs.queue(conn, other, "process_posting", posting(1))
        jobs.queue(conn, OWNER, "rate_match", posting(7))
        assert jobs.any_queued(conn, OWNER, "process_posting") is False
        assert jobs.any_queued(conn, other, "process_posting") is True

        rows = conn.execute(
            f"""SELECT p.id, {jobs.queued_for("rate_match", "p.id", "p.owner")} AS rating
                FROM (VALUES (7, %(owner)s::uuid), (8, %(owner)s::uuid), (7, %(other)s::uuid))
                     AS p (id, owner)""",
            {"owner": OWNER, "other": other},
        ).fetchall()
    assert [row["rating"] for row in rows] == [True, False, False]


def claim_all() -> list[str]:
    """Claim and finish every job that can be claimed, as one worker would."""
    kinds = []
    with connect() as conn:
        while job := jobs.claim(conn):
            kinds.append(job["kind"])
            jobs.done(conn, job)
    return kinds


def test_the_persons_work_is_claimed_first_and_eval_cases_last() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, "eval_case", {"run_id": 1, "case_id": "a"})
        jobs.queue(conn, OWNER, "process_posting", posting(1))
        jobs.queue(conn, OWNER, "search", {"search_id": 1})

    assert claim_all() == ["process_posting", "search", "eval_case"]
    assert queued() == []


def test_a_paused_steps_work_waits_in_the_queue() -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO step_pauses (user_id, step, failures, paused_until)
               VALUES (%s, 'filter', 3, now() + interval '1 hour')""",
            (OWNER,),
        )
        jobs.queue(conn, OWNER, "process_posting", posting(1))
        jobs.queue(conn, OWNER, "rate_match", posting(1))

    assert claim_all() == ["rate_match"]
    assert [kind for kind, _ in queued()] == ["process_posting"]


def test_a_job_is_claimed_once_when_two_workers_claim_together() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, "process_posting", posting(1))
    with (
        psycopg.connect(TEST_DB, row_factory=dict_row) as first,
        psycopg.connect(TEST_DB, row_factory=dict_row) as second,
    ):
        # The first claim's transaction is still open when the second worker looks.
        assert jobs.claim(first) is not None
        assert jobs.claim(second) is None
        first.commit()
        # Once the claim is saved, the job is taken while it runs.
        assert jobs.claim(second) is None


def test_a_taken_job_counts_as_queued_until_it_is_done() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, "rate_match", posting(7))
        job = jobs.claim(conn)
        assert job is not None
        # Ratings and Eval Runs wait for work still running, not only work still queued.
        assert jobs.any_queued(conn, OWNER, "rate_match") is True
        rating_queued: Any = conn.execute(
            f"SELECT {jobs.queued_for('rate_match', '7', '%s')} AS queued", (OWNER,)
        ).fetchone()
        assert rating_queued["queued"] is True

        jobs.done(conn, job)
        assert jobs.any_queued(conn, OWNER, "rate_match") is False


def test_jobs_a_stopped_worker_had_taken_are_let_go_at_start() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, "process_posting", posting(1), posting(2))
        assert jobs.claim(conn) is not None

        jobs.forget_taken(conn)

    # As before jobs were kept while taken, a crash loses the job it was running; the rest wait.
    assert queued() == [("process_posting", posting(2))]


def test_eval_cases_run_one_at_a_time_while_other_work_goes_on() -> None:
    with connect() as conn:
        jobs.queue(conn, OWNER, jobs.EVAL_CASE, {"run_id": "1", "case_id": "a"})
        jobs.queue(conn, OWNER, jobs.EVAL_CASE, {"run_id": "1", "case_id": "b"})
        first = jobs.claim(conn)
        assert first["kind"] == jobs.EVAL_CASE
        # Another thread finds no Eval Case to take while one runs, but still takes other work.
        assert jobs.claim(conn) is None
        jobs.queue(conn, OWNER, "rate_match", posting(1))
        assert jobs.claim(conn)["kind"] == "rate_match"

        jobs.done(conn, first)
        assert jobs.claim(conn)["payload"]["case_id"] == "b"
