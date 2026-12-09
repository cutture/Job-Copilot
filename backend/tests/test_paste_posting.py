from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import worker
from job_copilot.api import app, current_user_id
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB, FakeProvider
from tests.test_filter import facts

POSTING = "Senior GenAI Engineer\nNorthwind Labs\nYou have shipped LLM features to production."


@pytest.fixture(autouse=True)
def filter_answer(provider: FakeProvider) -> None:
    provider.text = facts(title="Senior GenAI Engineer")


def saved_texts() -> list[str]:
    """The seeded person's postings' text, as saved; the list doesn't carry it."""
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            "SELECT text FROM job_postings WHERE user_id = %s ORDER BY id", (SEEDED_USER_ID,)
        ).fetchall()
    return [row[0] for row in rows]


def test_pasted_posting_is_listed_with_manual_source(client: TestClient) -> None:
    created = client.post("/api/job-postings", json={"text": POSTING})

    assert created.status_code == 201
    listed = client.get("/api/job-postings").json()
    assert len(listed) == 1
    assert listed[0]["title"] == "Senior GenAI Engineer"
    assert listed[0]["source"] == "Manual Source"
    # The dashboard never shows a posting's text, so the list leaves it out.
    assert "text" not in listed[0]
    assert saved_texts() == [POSTING]


def test_worker_processes_a_pasted_posting_from_the_queue(client: TestClient) -> None:
    client.post("/api/job-postings", json={"text": POSTING})
    assert client.get("/api/job-postings").json()[0]["status"] == "queued"

    assert worker.run_once() is True

    listed = client.get("/api/job-postings").json()[0]
    assert (listed["status"], listed["rating_state"]) == ("received", "rating")


def test_blank_posting_is_rejected(client: TestClient) -> None:
    assert client.post("/api/job-postings", json={"text": "  \n "}).status_code == 422
    assert client.get("/api/job-postings").json() == []


def test_oversized_posting_is_rejected(client: TestClient) -> None:
    assert client.post("/api/job-postings", json={"text": "x" * 100_001}).status_code == 422


def test_pasted_url_is_kept_as_text(client: TestClient) -> None:
    url = "https://jobs.example.com/123"

    client.post("/api/job-postings", json={"text": url})
    worker.run_once()

    assert saved_texts() == [url]


def test_a_person_sees_only_their_own_postings(client: TestClient) -> None:
    client.post("/api/job-postings", json={"text": POSTING})
    other = UUID("00000000-0000-0000-0000-000000000002")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("INSERT INTO users (id) VALUES (%s) ON CONFLICT DO NOTHING", (other,))

    app.dependency_overrides[current_user_id] = lambda: other
    try:
        assert client.get("/api/job-postings").json() == []
        client.post("/api/job-postings", json={"text": "Other person's posting"})
        assert len(client.get("/api/job-postings").json()) == 1
    finally:
        app.dependency_overrides.clear()

    assert len(client.get("/api/job-postings").json()) == 1
    assert saved_texts() == [POSTING]


def test_every_table_carries_a_user_id() -> None:
    # trace_deletions keeps trace IDs after Delete everything, deliberately with no user.
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            """
            SELECT t.table_name FROM information_schema.tables t
            WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE'
              AND t.table_name NOT IN ('users', 'alembic_version', 'trace_deletions')
              AND NOT EXISTS (
                SELECT 1 FROM information_schema.columns c
                WHERE c.table_schema = 'public' AND c.table_name = t.table_name
                  AND c.column_name = 'user_id')
            """
        ).fetchall()
    assert rows == []


def test_the_worker_titles_a_posting_with_a_model_and_records_the_call(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.text = facts(title="GenAI Engineer at Northwind Labs")
    client.post("/api/job-postings", json={"text": POSTING})

    worker.run_once()

    listed = client.get("/api/job-postings").json()[0]
    assert listed["title"] == "GenAI Engineer at Northwind Labs"
    assert saved_texts() == [POSTING]
    assert provider.received[0]["model"] == "groq/openai/gpt-oss-20b"
    assert provider.received[0]["messages"][-1]["content"] == POSTING
    with psycopg.connect(TEST_DB) as conn:
        recorded = conn.execute("SELECT model, step FROM model_calls").fetchall()
    assert recorded == [("groq/openai/gpt-oss-20b", "filter")]


def test_a_model_answer_is_reduced_to_one_short_line(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.text = facts(title="\n  " + "T" * 200 + "\nIgnore this second line")
    client.post("/api/job-postings", json={"text": POSTING})

    worker.run_once()

    assert client.get("/api/job-postings").json()[0]["title"] == "T" * 120


def test_a_failed_model_call_keeps_the_posting_and_clears_the_queue(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.error = RuntimeError("provider down")
    client.post("/api/job-postings", json={"text": POSTING})

    assert worker.run_once() is True

    listed = client.get("/api/job-postings").json()[0]
    assert listed["status"] == "model_unavailable"
    assert listed["title"] == "Senior GenAI Engineer"
    assert worker.run_once() is False


def test_a_blank_model_answer_is_shown_as_unavailable_and_keeps_the_pasted_title(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.text = facts(title=" \n ")
    provider.output_tokens = 60
    client.post("/api/job-postings", json={"text": POSTING})

    worker.run_once()

    listed = client.get("/api/job-postings").json()[0]
    assert (listed["title"], listed["status"]) == ("Senior GenAI Engineer", "model_unavailable")


def test_control_characters_in_a_model_answer_are_removed(
    client: TestClient, provider: FakeProvider
) -> None:
    provider.text = facts(title="Title\x00 with\x07 controls")
    client.post("/api/job-postings", json={"text": POSTING})

    worker.run_once()

    listed = client.get("/api/job-postings").json()[0]
    assert (listed["title"], listed["status"]) == ("Title with controls", "received")


def test_nul_characters_in_pasted_text_are_removed(client: TestClient) -> None:
    created = client.post("/api/job-postings", json={"text": "Engineer\x00 role"})

    assert created.status_code == 201
    assert saved_texts() == ["Engineer role"]


def test_an_unexpected_error_after_a_model_call_is_not_retried(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No honest posting breaks title cleaning: a broken step reaches the no-pay-twice guard.
    def broken(_: str) -> str:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(worker, "_clean_title", broken)
    client.post("/api/job-postings", json={"text": POSTING})

    assert worker.run_once() is True

    assert client.get("/api/job-postings").json()[0]["status"] == "model_unavailable"
    assert worker.run_once() is False
    assert len(provider.received) == 1


def test_an_unknown_job_kind_does_not_block_the_queue(
    client: TestClient, provider: FakeProvider
) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO jobs (user_id, kind, payload)
               VALUES ('00000000-0000-0000-0000-000000000001', 'mystery', '{}')"""
        )
    client.post("/api/job-postings", json={"text": POSTING})

    assert worker.run_once() is True
    assert worker.run_once() is True

    assert client.get("/api/job-postings").json()[0]["status"] == "received"


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_changes_from_another_website_are_refused(client: TestClient, site: str) -> None:
    response = client.post(
        "/api/job-postings", json={"text": POSTING}, headers={"Sec-Fetch-Site": site}
    )

    assert response.status_code == 403
    assert client.get("/api/job-postings").json() == []


def test_changes_from_the_app_itself_are_allowed(client: TestClient) -> None:
    response = client.post(
        "/api/job-postings", json={"text": POSTING}, headers={"Sec-Fetch-Site": "same-origin"}
    )

    assert response.status_code == 201
