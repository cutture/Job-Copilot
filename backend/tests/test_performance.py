"""How long the app takes where a person's data grows, with invented data at a seeded volume.

Run with `pytest -m perf -s`; the normal suite skips these. Each check prints its time, and its
limit is about ten times what it should take, so only a real slowdown fails it. If one fails,
find the slowdown rather than raising the limit.
"""

import json
import time
from collections.abc import Callable
from functools import partial
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import worker
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB, FakeProvider
from tests.test_application_pack import EDUCATION, apply, rated_match, run_worker
from tests.test_filter import facts
from tests.test_rating import set_profile
from tests.test_review_and_record import ready_pack, review
from tests.test_search import FakeSources, fake_sources, job, watch  # noqa: F401

pytestmark = pytest.mark.perf

POSTINGS, MATCHES, APPLICATIONS = 2_000, 1_500, 300
# Model calls per Application: about 20 with Filter, rating, a Pack's sections and their
# Verification, a rewrite or two and some Form answers.
CALLS_PER_APPLICATION = 20


def timed[T](what: str, limit: float, run: Callable[[], T]) -> T:
    start = time.perf_counter()
    result = run()
    took = time.perf_counter() - start
    print(f"\n{what}: {took:.3f}s (limit {limit}s)")
    assert took < limit, f"{what} took {took:.3f}s, over its {limit}s limit"
    return result


def seed_volume(client: TestClient, provider: FakeProvider) -> None:
    """One Application made through the real journey, copied up to the seeded volume."""
    application_id = ready_pack(client, provider)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        row: Any = conn.execute(
            "SELECT job_posting_id FROM applications WHERE id = %s", (application_id,)
        ).fetchone()
        posting_id = row[0]
        conn.execute(
            """INSERT INTO job_postings (user_id, source, title, text, status, created_at,
                                         posting_type, employer, posted_on, external_id,
                                         credit_url, apply_url)
               SELECT user_id, source, title || ' ' || n, text, status,
                      created_at - n * interval '1 minute', posting_type, employer, posted_on,
                      'perf-' || n, credit_url, apply_url
               FROM job_postings, generate_series(1, %s) n WHERE id = %s""",
            (POSTINGS - 1, posting_id),
        )
        conn.execute(
            """INSERT INTO matches (job_posting_id, user_id, band, nice_met, reasons, gaps,
                                    profile_prompts, requirements, rubric_version, seniority)
               SELECT p.id, m.user_id, m.band, m.nice_met, m.reasons, m.gaps, m.profile_prompts,
                      m.requirements, m.rubric_version, m.seniority
               FROM matches m,
                    (SELECT id FROM job_postings WHERE external_id LIKE 'perf-%%'
                     ORDER BY created_at DESC LIMIT %s) p
               WHERE m.job_posting_id = %s""",
            (MATCHES - 1, posting_id),
        )
        conn.execute(
            """INSERT INTO applications (user_id, job_posting_id, source, band, requirements,
                                         rubric_version)
               SELECT a.user_id, m.job_posting_id, a.source, a.band, a.requirements,
                      a.rubric_version
               FROM applications a,
                    (SELECT job_posting_id FROM matches WHERE job_posting_id <> %s
                     ORDER BY rated_at LIMIT %s) m
               WHERE a.id = %s""",
            (posting_id, APPLICATIONS - 1, application_id),
        )
        conn.execute(
            """INSERT INTO application_packs (user_id, application_id, version, status, resume,
                                              cover_letter, removed_claims, model, draft)
               SELECT a.user_id, a.id, 1, p.status, p.resume, p.cover_letter, p.removed_claims,
                      p.model, p.draft
               FROM application_packs p, applications a
               WHERE p.application_id = %s AND a.id <> %s""",
            (application_id, application_id),
        )
        conn.execute(
            """INSERT INTO model_calls (user_id, model, step, input_tokens, output_tokens,
                                        cost_usd, application_id)
               SELECT a.user_id, 'claude-haiku', 'pack_resume', 1000, 500, 0.001, a.id
               FROM applications a, generate_series(1, %s) n WHERE a.user_id = %s""",
            (CALLS_PER_APPLICATION, SEEDED_USER_ID),
        )


def test_the_dashboard_lists_stay_quick_with_a_years_postings(
    client: TestClient, provider: FakeProvider
) -> None:
    seed_volume(client, provider)
    postings = timed("Job Postings list", 1.0, lambda: client.get("/api/job-postings"))
    assert postings.status_code == 200
    assert len(postings.json()) == POSTINGS
    print(f"Job Postings list payload: {len(postings.content) / 1024:.0f} KiB")
    status = timed(
        "Eval status, 20 times", 1.0, lambda: [client.get("/api/evals/status") for _ in range(20)]
    )
    assert all(r.status_code == 200 for r in status)
    applications = timed("Applications list", 1.0, lambda: client.get("/api/applications"))
    assert applications.status_code == 200
    assert len(applications.json()) == APPLICATIONS


def test_the_worker_picks_its_next_job_quickly_from_a_long_queue() -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        # A paused step's work waits, so the worker must look past all of it.
        conn.execute(
            """INSERT INTO step_pauses (user_id, step, failures, paused_until)
               VALUES (%s, 'rating', 3, now() + interval '30 minutes')""",
            (SEEDED_USER_ID,),
        )
        conn.execute(
            """INSERT INTO jobs (user_id, kind, payload)
               SELECT %s, 'rate_match', jsonb_build_object('job_posting_id', gen_random_uuid())
               FROM generate_series(1, 2000)""",
            (SEEDED_USER_ID,),
        )
        conn.execute(
            """INSERT INTO jobs (user_id, kind, payload)
               SELECT %s, 'eval_case', jsonb_build_object('run_id', 1, 'case_id', 'c' || n)
               FROM generate_series(1, 3000) n""",
            (SEEDED_USER_ID,),
        )
    assert timed("Worker picking a job", 0.1, worker.run_once)
    with psycopg.connect(TEST_DB) as conn:
        left: dict[str, int] = dict(
            conn.execute("SELECT kind, count(*) FROM jobs GROUP BY kind").fetchall()
        )
    assert left == {"rate_match": 2000, "eval_case": 2999}


def test_search_now_takes_in_a_thousand_new_postings_quickly(
    client: TestClient,
    fake_sources: FakeSources,  # noqa: F811
) -> None:
    tokens = {f"employer{n}": (n + 1) * 10_000 for n in range(10)}
    for token, base in tokens.items():
        watch(client, fake_sources, token, f"Example Employer {token}")
        fake_sources.jobs[token] = [job(base + i, 1) for i in range(500)]
    # The first search sees 5,000 postings; their processing isn't what's measured.
    assert client.post("/api/search").status_code == 202
    assert worker.run_once()
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DELETE FROM jobs")
    for token, base in tokens.items():
        fake_sources.jobs[token] += [job(base + 5_000 + i, 0) for i in range(100)]

    assert client.post("/api/search").status_code == 202
    assert timed("Search now, 1,000 new of 6,000", 15.0, worker.run_once)
    with psycopg.connect(TEST_DB) as conn:
        added: Any = conn.execute("SELECT count(*) FROM job_postings").fetchone()
    assert added[0] == 6_000


def test_a_recheck_queues_a_windows_postings_quickly(
    client: TestClient,
    fake_sources: FakeSources,  # noqa: F811
) -> None:
    # One Source listing nothing, so the search job is almost all recheck.
    watch(client, fake_sources, "noopenings", "Example Employer")
    fake_sources.jobs["noopenings"] = []
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO profiles (user_id, recheck_due) VALUES (%s, true)
               ON CONFLICT (user_id) DO UPDATE SET recheck_due = true""",
            (SEEDED_USER_ID,),
        )
        conn.execute(
            """INSERT INTO job_postings (user_id, source, title, text, status, posted_on,
                                         external_id)
               SELECT %s, 'greenhouse', 'Engineer ' || n, 'An invented posting.', 'filtered',
                      current_date - n %% 10, 'recheck-' || n
               FROM generate_series(1, 5000) n""",
            (SEEDED_USER_ID,),
        )

    assert client.post("/api/search").status_code == 202
    assert timed("Recheck of 5,000 postings", 5.0, worker.run_once)
    with psycopg.connect(TEST_DB) as conn:
        queued: Any = conn.execute(
            "SELECT count(*) FROM jobs WHERE user_id = %s AND kind = 'process_posting'",
            (SEEDED_USER_ID,),
        ).fetchone()
    assert queued[0] == 5_000


def long_pack(provider: FakeProvider, evidence: int) -> None:
    """A Pack at the writing limits, every Claim backed by Evidence."""

    def claim(text: str) -> dict[str, Any]:
        return {"text": text, "evidence": [evidence]}

    resume = {
        "skills": [claim(f"Skill number {n}") for n in range(30)],
        "experience": [
            {
                "heading": claim(f"Engineer, Example Co {r}, Jan 2015 to Jan 2016"),
                "bullets": [claim(f"Shipped project {r}-{b} to production") for b in range(5)],
            }
            for r in range(10)
        ],
        "education": [{"text": EDUCATION, "evidence": [0]}],
    }
    letter = {
        "paragraphs": [
            {"sentences": [claim(f"Sentence {p}-{s} about the work.") for s in range(4)]}
            for p in range(3)
        ]
    }
    checked = (
        [{"id": f"s{n}", "verdict": "reworded", "evidence": [evidence]} for n in range(30)]
        + [{"id": f"e{r}", "verdict": "reworded", "evidence": [evidence]} for r in range(10)]
        + [
            {"id": f"e{r}b{b}", "verdict": "reworded", "evidence": [evidence]}
            for r in range(10)
            for b in range(5)
        ]
        + [{"id": "d0", "verdict": "reworded", "evidence": [0]}]
        + [
            {"id": f"c{p}s{s}", "verdict": "reworded", "evidence": [evidence]}
            for p in range(3)
            for s in range(4)
        ]
    )
    provider.tasks = {
        "resume": json.dumps(resume),
        "cover_letter": json.dumps(letter),
        "verify": json.dumps({"statements": checked}),
    }


def test_a_long_pack_downloads_quickly_in_every_format(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    set_profile(client, education=EDUCATION, name="Sam Rivera", contact="sam@example.com")
    long_pack(provider, ids["python"])
    application_id = apply(client, posting_id)["id"]
    run_worker()
    review(client, application_id)
    for name in ("resume.docx", "cover-letter.docx", "resume.pdf", "cover-letter.pdf"):
        url = f"/api/applications/{application_id}/{name}"
        response = timed(f"Download {name}", 3.0, partial(client.get, url))
        assert response.status_code == 200, response.text


def test_export_and_delete_everything_stay_quick_with_a_years_data(
    client: TestClient, provider: FakeProvider
) -> None:
    seed_volume(client, provider)
    exported = timed("Export", 10.0, lambda: client.get("/api/export"))
    assert exported.status_code == 200
    deleted = timed(
        "Delete everything",
        10.0,
        lambda: client.post("/api/delete-everything", json={"confirm": "DELETE"}),
    )
    assert deleted.status_code == 200, deleted.text
    assert client.get("/api/job-postings").json() == []


def test_three_worker_threads_drain_filter_work_much_faster_than_one(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.text = facts(title="Senior GenAI Engineer")
    # Each model call waits, as a real one does, so the threads have waiting to overlap.
    provider.during = partial(time.sleep, 0.3)

    def paste(batch: str) -> None:
        for n in range(30):
            text = f"Invented role {batch}{n}\nExample Employer\nYou have shipped LLM features."
            assert client.post("/api/job-postings", json={"text": text}).status_code == 201

    def drain(threads: int) -> float:
        start = time.perf_counter()
        timed(
            f"30 pasted postings, {threads} worker threads",
            120.0,
            partial(worker.run_workers, threads, True),
        )
        return time.perf_counter() - start

    paste("a")
    one = drain(1)
    paste("b")
    three = drain(3)
    assert three < one * 0.6
