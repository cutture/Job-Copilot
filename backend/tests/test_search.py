"""Watchlist and Search now journeys. Only Source responses and models are faked."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import rating, sources, worker
from job_copilot.api import app, current_user_id
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB, FakeProvider
from tests.test_filter import facts, prefer
from tests.test_rating import add_evidence, answer

TODAY = datetime.now(UTC).date()


def job(job_id: int, days_old: int | None, title: str = "Applied AI Engineer") -> dict[str, Any]:
    posted = (
        {"first_published": f"{TODAY - timedelta(days=days_old)}T10:00:00+00:00"}
        if days_old is not None
        else {}
    )
    return {
        "id": job_id,
        "title": title,
        "updated_at": f"{TODAY}T10:00:00+00:00",
        **posted,
        "location": {"name": "Remote"},
        "absolute_url": f"https://job-boards.greenhouse.io/board/jobs/{job_id}",
        "content": "&lt;p&gt;Build retrieval systems with Python.&lt;/p&gt;",
    }


@dataclass
class FakeSources:
    """Greenhouse Sources by token: a name and jobs, or an error to raise."""

    names: dict[str, str] = field(default_factory=dict)
    jobs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    down: set[str] = field(default_factory=set)
    fetched: list[str] = field(default_factory=list)

    def fetch(self, url: str) -> Any:
        self.fetched.append(url)
        token = url.split("/boards/")[1].split("/")[0].split("?")[0]
        if token in self.down:
            raise httpx.ConnectError("down")
        if token not in self.names:
            raise httpx.HTTPStatusError(
                "not found", request=httpx.Request("GET", url), response=httpx.Response(404)
            )
        if "/jobs" in url:
            return {"jobs": self.jobs.get(token, []), "meta": {}}
        return {"name": self.names[token]}


@pytest.fixture
def fake_sources(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> FakeSources:
    fake = FakeSources()
    monkeypatch.setattr(sources, "fetch_json", fake.fetch)
    # Searches in a test run back to back, so no Source waits for its poll interval.
    monkeypatch.setattr(sources.GREENHOUSE, "poll_interval", timedelta(seconds=0))
    provider.text = facts()
    provider.steps = {"rating": json.dumps(answer())}
    return fake


def watch(client: TestClient, fake_sources: FakeSources, token: str, name: str) -> dict[str, Any]:
    fake_sources.names[token] = name
    response = client.post(
        "/api/watchlist", json={"url": f"https://job-boards.greenhouse.io/{token}"}
    )
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    return entry


def search(client: TestClient) -> None:
    assert client.post("/api/search").status_code == 202
    while worker.run_once():
        pass


def saved_texts() -> list[str]:
    """The seeded person's postings' text, as saved; the list doesn't carry it."""
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            "SELECT text FROM job_postings WHERE user_id = %s ORDER BY id", (SEEDED_USER_ID,)
        ).fetchall()
    return [row[0] for row in rows]


def saved_text(posting_id: str) -> str:
    """A posting's text as saved; the Job Postings list doesn't carry it."""
    with psycopg.connect(TEST_DB) as conn:
        row: Any = conn.execute(
            "SELECT text FROM job_postings WHERE id = %s AND user_id = %s",
            (posting_id, SEEDED_USER_ID),
        ).fetchone()
    text: str = row[0]
    return text


def listed(client: TestClient) -> dict[str, dict[str, Any]]:
    return {p["title"]: p for p in client.get("/api/job-postings").json()}


def test_an_employer_is_added_from_its_careers_url(
    client: TestClient, fake_sources: FakeSources
) -> None:
    entry = watch(client, fake_sources, "northwindlabs", "Northwind Labs")

    assert (entry["name"], entry["source"]) == ("Northwind Labs", "Greenhouse")
    assert client.get("/api/watchlist").json() == [entry]
    again = client.post(
        "/api/watchlist", json={"url": "https://boards.greenhouse.io/northwindlabs"}
    )
    assert again.status_code == 409


@pytest.mark.parametrize(
    ("url", "message"),
    [
        (
            "https://jobs.smartrecruiters.com/northwindlabs",
            "Supported Sources: Greenhouse, Ashby, Lever, Workable, Recruitee.",
        ),
        ("https://careers.example.com/jobs", "isn't supported yet"),
        ("https://job-boards.greenhouse.io/nosuchboard", "couldn't find that employer"),
    ],
)
def test_an_unsupported_or_missing_employer_is_explained(
    client: TestClient, fake_sources: FakeSources, url: str, message: str
) -> None:
    response = client.post("/api/watchlist", json={"url": url})

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert client.get("/api/watchlist").json() == []


def test_search_now_adds_new_postings_within_the_search_window_through_filter(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [
        job(1, 3, "Applied AI Engineer"),
        job(2, 15, "Edge Of Window Engineer"),
        job(3, 16, "Too Old Engineer"),
        job(4, None, "Undated Engineer"),
    ]

    search(client)

    postings = listed(client)
    assert set(postings) == {"Applied AI Engineer", "Edge Of Window Engineer", "Undated Engineer"}
    new = postings["Applied AI Engineer"]
    assert (new["source"], new["employer"], new["status"]) == (
        "Greenhouse",
        "Northwind Labs",
        "received",
    )
    assert new["posted_on"] == str(TODAY - timedelta(days=3))
    assert new["credit_url"] == "https://job-boards.greenhouse.io/northwindlabs"
    assert new["apply_url"] == "https://job-boards.greenhouse.io/board/jobs/1"
    undated = postings["Undated Engineer"]
    assert (undated["posted_on"], undated["date_provided"]) == (str(TODAY), False)


def test_a_search_adds_only_postings_not_seen_before_and_keeps_delayed_ones(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]
    search(client)
    # The next search sees the same posting again, plus one published 10 days ago that the
    # Source only listed now.
    fake_sources.jobs["northwindlabs"] = [job(1, 2), job(2, 10, "Delayed Engineer")]

    search(client)

    titles = [p["title"] for p in client.get("/api/job-postings").json()]
    assert sorted(titles) == ["Applied AI Engineer", "Delayed Engineer"]


def test_a_shorter_search_window_is_respected_and_15_is_the_most(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client, search_window_days=7)
    assert client.get("/api/profile").json()["search_window_days"] == 7
    assert client.put("/api/profile", json={"search_window_days": 16}).status_code == 422
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [
        job(1, 7, "Week Old Engineer"),
        job(2, 8, "Older Engineer"),
    ]

    search(client)

    assert set(listed(client)) == {"Week Old Engineer"}


def test_one_failing_source_doesnt_stop_the_others_and_its_failure_is_shown(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    watch(client, fake_sources, "contoso", "Contoso")
    fake_sources.jobs["contoso"] = [job(1, 1, "Contoso Engineer")]
    fake_sources.down.add("northwindlabs")

    search(client)

    assert set(listed(client)) == {"Contoso Engineer"}
    entries = {e["name"]: e for e in client.get("/api/watchlist").json()}
    assert entries["Northwind Labs"]["failure"] == (
        "We couldn't reach Northwind Labs on Greenhouse. We'll try again on the next search."
    )
    assert entries["Contoso"]["failure"] is None


def test_postings_from_a_source_that_was_down_arent_lost(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 5)]
    fake_sources.down.add("northwindlabs")
    search(client)
    fake_sources.down.clear()

    search(client)

    assert set(listed(client)) == {"Applied AI Engineer"}
    assert client.get("/api/watchlist").json()[0]["failure"] is None


def test_an_expired_posting_leaves_results_but_is_kept(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2), job(2, 2, "Closing Engineer")]
    search(client)
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]

    search(client)

    assert set(listed(client)) == {"Applied AI Engineer"}
    # Kept so an Application can stay attached to it.
    assert expired_titles() == ["Closing Engineer"]


def expired_titles() -> list[str]:
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            "SELECT title FROM job_postings WHERE expired_at IS NOT NULL ORDER BY title"
        ).fetchall()
    return [row[0] for row in rows]


def test_removing_an_employer_expires_its_postings(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    entry = watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]
    search(client)

    assert client.delete(f"/api/watchlist/{entry['id']}").status_code == 204

    assert listed(client) == {}
    assert expired_titles() == ["Applied AI Engineer"]


def test_a_posting_without_an_https_apply_link_isnt_added(
    client: TestClient, fake_sources: FakeSources
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    plain = {**job(2, 1, "Plain Link Engineer"), "absolute_url": "http://example.com/jobs/2"}
    fake_sources.jobs["northwindlabs"] = [job(1, 1), plain]

    search(client)

    assert set(listed(client)) == {"Applied AI Engineer"}
    assert listed(client)["Applied AI Engineer"]["credit_text"] == "on Greenhouse job board"


def test_a_search_left_unfinished_frees_search_now_after_30_minutes(
    client: TestClient, fake_sources: FakeSources
) -> None:
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    assert client.post("/api/search").status_code == 202
    assert client.get("/api/search").json()["searching"] is True

    with psycopg.connect(TEST_DB) as conn:
        conn.execute("UPDATE searches SET created_at = now() - interval '31 minutes'")

    assert client.get("/api/search").json()["searching"] is False


def test_search_now_respects_the_daily_run_limit(
    client: TestClient, fake_sources: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SEARCHES_PER_DAY", "2")
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    assert client.get("/api/search").json() == {
        "runs_left": 2,
        "daily_limit": 2,
        "searching": False,
    }

    search(client)
    assert client.post("/api/search").json()["runs_left"] == 0
    assert client.get("/api/search").json()["searching"] is True

    refused = client.post("/api/search")
    assert refused.status_code == 429
    assert (
        refused.json()["detail"]
        == "Today's 2 searches are used. Search is available again tomorrow."
    )


def test_the_daily_limit_defaults_to_5(client: TestClient, fake_sources: FakeSources) -> None:
    assert client.get("/api/search").json()["daily_limit"] == 5


def test_search_needs_an_employer_on_the_watchlist(client: TestClient) -> None:
    response = client.post("/api/search")

    assert response.status_code == 409
    assert client.get("/api/search").json()["runs_left"] == 5


def test_a_source_is_polled_no_more_often_than_it_declares(
    client: TestClient, fake_sources: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources.GREENHOUSE, "poll_interval", timedelta(hours=1))
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.fetched.clear()

    search(client)
    refused = client.post("/api/search")

    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "Your Sources were all checked a moment ago. Search again in 60 minutes."
    )
    assert client.get("/api/search").json()["runs_left"] == 4
    assert len([url for url in fake_sources.fetched if "/jobs" in url]) == 1


def test_after_a_preference_change_the_next_search_rechecks_postings_in_the_window(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    prefer(client, work_type="employment")
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2, "Freelance AI Engineer")]
    provider.text = facts(title="Freelance AI Engineer", posting_type="freelance")
    search(client)
    assert listed(client)["Freelance AI Engineer"]["status"] == "filtered"

    prefer(client, work_type="employment_and_freelance")
    search(client)

    assert listed(client)["Freelance AI Engineer"]["status"] == "received"


def test_a_preference_filter_doesnt_read_triggers_no_recheck(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]
    search(client)
    calls = len(provider.received)

    prefer(client, education="Invented degree", search_window_days=10)
    search(client)

    assert len(provider.received) == calls


def test_a_recheck_leaves_postings_with_an_application_alone(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]
    search(client)
    posting = listed(client)["Applied AI Engineer"]
    add_evidence(client, "Built retrieval systems with Python")
    applied = client.post("/api/applications", json={"job_posting_id": posting["id"]})
    assert applied.status_code == 201
    filtered = len([c for c in provider.received if c["step"] == "filter"])

    prefer(client, work_type="employment")
    search(client)

    assert len([c for c in provider.received if c["step"] == "filter"]) == filtered
    assert listed(client)["Applied AI Engineer"]["status"] == "received"


def test_a_recheck_includes_postings_a_model_couldnt_process(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    prefer(client, work_type="employment")
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2)]
    good = provider.text
    provider.text = "Looks like a great job!"
    search(client)
    assert listed(client)["Applied AI Engineer"]["status"] == "model_unavailable"

    provider.text = good
    prefer(client)
    search(client)

    assert listed(client)["Applied AI Engineer"]["status"] == "received"


def test_a_pasted_posting_is_always_added_and_has_no_posting_date(
    client: TestClient, fake_sources: FakeSources
) -> None:
    created = client.post("/api/job-postings", json={"text": "Applied AI Engineer\nRemote"})

    posting = created.json()
    assert (posting["source"], posting["posted_on"], posting["date_provided"]) == (
        "Manual Source",
        None,
        True,
    )


def test_each_person_has_their_own_watchlist(client: TestClient, fake_sources: FakeSources) -> None:
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    other = UUID("00000000-0000-0000-0000-000000000002")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("INSERT INTO users (id) VALUES (%s) ON CONFLICT DO NOTHING", (other,))
    app.dependency_overrides[current_user_id] = lambda: other
    try:
        assert client.get("/api/watchlist").json() == []
        assert client.post("/api/search").status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_a_search_still_starts_when_its_eval_run_cant_be_queued(
    client: TestClient, fake_sources: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    from job_copilot import eval_runs

    # No honest search fails to queue Eval Runs: a broken queue reaches the start-anyway guard.
    def broken(*args: Any, **kwargs: Any) -> None:
        raise OSError("the cases file is missing")

    monkeypatch.setattr(eval_runs, "start", broken)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")

    response = client.post("/api/search")

    assert response.status_code == 202
    assert response.json()["searching"] is True


def rating_states(client: TestClient) -> dict[str, str]:
    return {p["title"]: p["rating_state"] for p in client.get("/api/job-postings").json()}


def test_a_search_rates_its_newest_postings_up_to_the_limit_and_the_next_rates_the_rest(
    client: TestClient, fake_sources: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rating, "RATINGS_PER_RUN", 2)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [
        job(n, n, f"Engineer posted {n} days ago") for n in range(5)
    ]

    search(client)

    assert rating_states(client) == {
        "Engineer posted 0 days ago": "rated",
        "Engineer posted 1 days ago": "rated",
        "Engineer posted 2 days ago": "waiting",
        "Engineer posted 3 days ago": "waiting",
        "Engineer posted 4 days ago": "waiting",
    }

    # The next search finds nothing new, and rates the newest of those still waiting.
    search(client)

    assert list(rating_states(client).values()).count("waiting") == 1
    assert rating_states(client)["Engineer posted 4 days ago"] == "waiting"


def test_a_pasted_posting_is_rated_at_once_without_rating_those_waiting(
    client: TestClient, fake_sources: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rating, "RATINGS_PER_RUN", 0)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 1, "Engineer from the search")]
    search(client)
    # The search now has a rating left to spend, which a paste must not spend.
    monkeypatch.setattr(rating, "RATINGS_PER_RUN", 1)

    client.post("/api/job-postings", json={"text": "A pasted posting, written in English."})
    while worker.run_once():
        pass

    assert rating_states(client) == {
        "Engineer from the search": "waiting",
        # The title the fake Filter model reads from any pasted text.
        "Senior GenAI Engineer, Northwind Labs": "rated",
    }


def test_a_preference_change_doesnt_rate_a_rated_pasted_posting_again(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    prefer(client)
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    client.post("/api/job-postings", json={"text": "A pasted posting, written in English."})
    search(client)
    ratings = len([c for c in provider.received if c["step"] == "rating"])
    assert ratings == 1

    prefer(client, work_type="employment")
    search(client)

    assert len([c for c in provider.received if c["step"] == "rating"]) == ratings


def test_the_next_search_tries_again_postings_no_model_could_read(
    client: TestClient, fake_sources: FakeSources, provider: FakeProvider
) -> None:
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 2, "Found engineer"), job(2, 5, "Older engineer")]
    good = provider.text
    provider.text = "Looks like a great job!"
    search(client)
    client.post("/api/job-postings", json={"text": "A pasted posting, written in English."})
    search(client)
    assert {p["status"] for p in listed(client).values()} == {"model_unavailable"}

    # Still failing: each stays as it is, for the run after.
    prefer(client, search_window_days=3)
    search(client)
    assert {p["status"] for p in listed(client).values()} == {"model_unavailable"}

    provider.text = good
    search(client)

    statuses = {title: p["status"] for title, p in listed(client).items()}
    assert statuses == {
        "Found engineer": "received",
        # The pasted posting's title is the one the Filter model reads from it.
        "Senior GenAI Engineer, Northwind Labs": "received",
        # Outside the Search Window, so it isn't tried again.
        "Older engineer": "model_unavailable",
    }
