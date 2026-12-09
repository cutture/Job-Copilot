"""Several worker threads share one queue: each job runs once, and ratings and Eval Runs wait
for work still running, not only work still queued."""

import time
from collections import Counter
from functools import partial
from typing import Any

from fastapi.testclient import TestClient

from job_copilot import jobs, rating, worker
from job_copilot.db import SEEDED_USER_ID, connect
from job_copilot.filter import FILTER_MODEL
from tests.conftest import FakeProvider
from tests.test_rating import add_evidence, set_profile
from tests.test_search import FakeBoards, boards, job, watch  # noqa: F401

OWNER = SEEDED_USER_ID


def test_three_threads_filter_every_posting_once_and_rate_each_at_most_once(
    client: TestClient,
    provider: FakeProvider,
    boards: FakeBoards,  # noqa: F811
) -> None:
    set_profile(client)
    add_evidence(client)
    watch(client, boards, "northwindlabs", "Northwind Labs")
    boards.jobs["northwindlabs"] = [job(n, 1, f"Applied AI Engineer {n}") for n in range(12)]
    for n in range(5):
        text = f"Invented role {n}\nExample Employer\nYou have shipped LLM features."
        assert client.post("/api/job-postings", json={"text": text}).status_code == 201
    assert client.post("/api/search").status_code == 202
    # Each model call waits a little, so the threads' work overlaps.
    provider.during = partial(time.sleep, 0.02)

    worker.run_workers(3, until_empty=True)

    with connect() as conn:
        postings: Any = conn.execute(
            "SELECT count(*) AS n FROM job_postings WHERE user_id = %s AND status <> 'queued'",
            (OWNER,),
        ).fetchone()
        matches: Any = conn.execute(
            "SELECT count(*) AS n FROM matches WHERE user_id = %s", (OWNER,)
        ).fetchone()
    calls = Counter(call["model"] for call in provider.received)
    assert postings["n"] == 17
    assert calls[FILTER_MODEL] == 17
    assert matches["n"] > 0
    assert calls[rating.RATING_MODEL] == matches["n"]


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
