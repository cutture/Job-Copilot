"""Several worker threads share one queue: each job runs once, and ratings and Eval Runs wait
for work still running, not only work still queued."""

import threading
import time
from typing import Any
from uuid import UUID

import pytest

from job_copilot import jobs, rating, worker
from job_copilot.db import SEEDED_USER_ID, connect

OWNER = SEEDED_USER_ID


def test_three_threads_run_every_job_once_including_jobs_queued_while_they_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[tuple[str, str]] = []
    lock = threading.Lock()

    def record(kind: str) -> worker.Handler:
        def handle(user_id: UUID, payload: dict[str, Any]) -> None:
            time.sleep(0.02)
            with lock:
                ran.append((kind, payload[jobs.KEY_OF[kind]]))  # type: ignore[index]
            # A search queues its postings' Filter work while the other threads run.
            if kind == "search":
                with connect() as conn:
                    jobs.queue(
                        conn,
                        user_id,
                        "process_posting",
                        *({"job_posting_id": f"s{n}"} for n in range(5)),
                    )

        return handle

    for kind in ("process_posting", "rate_match", "search"):
        monkeypatch.setitem(worker.HANDLERS, kind, (record(kind), lambda user_id, payload: None))
    monkeypatch.setattr(rating, "queue_ratings", lambda user_id: None)
    with connect() as conn:
        jobs.queue(
            conn, OWNER, "process_posting", *({"job_posting_id": f"p{n}"} for n in range(20))
        )
        jobs.queue(conn, OWNER, "rate_match", *({"job_posting_id": f"r{n}"} for n in range(10)))
        jobs.queue(conn, OWNER, "search", {"search_id": "1"})

    worker.run_workers(3, until_empty=True)

    expected = (
        [("process_posting", f"p{n}") for n in range(20)]
        + [("rate_match", f"r{n}") for n in range(10)]
        + [("search", "1")]
        + [("process_posting", f"s{n}") for n in range(5)]
    )
    assert sorted(ran) == sorted(expected)
    with connect() as conn:
        assert not jobs.any_queued(conn, OWNER, "process_posting")


def test_a_searchs_ratings_wait_while_another_thread_still_filters_a_posting() -> None:
    with connect() as conn:
        search: Any = conn.execute(
            "INSERT INTO searches (user_id, ratings_queued) VALUES (%s, 0) RETURNING id", (OWNER,)
        ).fetchone()
        # One posting is filtered and waiting to be rated; another is still being filtered.
        for status in ("received", "queued"):
            conn.execute(
                """INSERT INTO job_postings (user_id, source, title, text, status, search_id)
                   VALUES (%s, 'Greenhouse', 'An invented role', 'An invented posting.', %s, %s)""",
                (OWNER, status, search["id"]),
            )
        jobs.queue(conn, OWNER, "process_posting", {"job_posting_id": "1"})
        # Another thread has taken that last Filter job and is still running it.
        assert jobs.claim(conn) is not None

    rating.queue_ratings(OWNER)
    with connect() as conn:
        assert not jobs.any_queued(conn, OWNER, "rate_match")

    # Once no Filter work is left, queued or running, the run's ratings start.
    with connect() as conn:
        jobs.drop_kind(conn, OWNER, "process_posting")
    rating.queue_ratings(OWNER)
    with connect() as conn:
        assert jobs.any_queued(conn, OWNER, "rate_match")
