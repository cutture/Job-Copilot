"""Jobicy as a job feed on the Watchlist: searched by the Profile's roles, credited, and asked
which postings have closed."""

from datetime import timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import sources
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB
from tests.test_search import TODAY, FakeSources, fake_sources, listed, saved_text, search

__all__ = ["fake_sources"]  # The fixture the searches below use.


def feed_job(job_id: int, days_old: int, title: str) -> dict[str, Any]:
    return {
        "id": job_id,
        "url": f"https://jobicy.com/jobs/{job_id}-invented-role",
        "jobTitle": title,
        "companyName": "Northwind Labs",
        "jobType": ["Full-Time"],
        "jobGeo": "LATAM,  Canada",
        "jobDescription": "<p>Build retrieval systems with Python.</p>",
        "pubDate": f"{TODAY - timedelta(days=days_old)}T10:00:00+00:00",
    }


class FakeJobicy:
    """Jobicy's feed and status check, beside the fake Greenhouse Sources."""

    def __init__(self, fake_sources: FakeSources) -> None:
        self.fake_sources = fake_sources
        self.jobs: list[dict[str, Any]] = []
        self.closed: set[int] = set()
        self.asked: list[str] = []
        self.status_down = False

    def fetch(self, url: str) -> Any:
        if not url.startswith("https://jobicy.com/"):
            return self.fake_sources.fetch(url)
        self.asked.append(url)
        if "/status" in url:
            if self.status_down:
                raise ValueError("Jobicy's status check is down")
            ids = url.split("ids=")[1].split("%2C")
            return {
                "jobs": [
                    {"id": int(i), "status": "closed" if int(i) in self.closed else "active"}
                    for i in ids
                ]
            }
        return {"jobs": self.jobs}


@pytest.fixture
def jobicy(monkeypatch: pytest.MonkeyPatch, fake_sources: FakeSources) -> FakeJobicy:
    fake = FakeJobicy(fake_sources)
    monkeypatch.setattr(sources, "fetch_json", fake.fetch)
    monkeypatch.setattr(sources.JOBICY, "poll_interval", timedelta(seconds=0))
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO profiles (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (SEEDED_USER_ID,)
        )
        conn.execute(
            "UPDATE profiles SET roles = %s WHERE user_id = %s",
            (["Applied AI Engineer"], SEEDED_USER_ID),
        )
    return fake


def test_jobicy_is_added_once_as_a_job_feed(client: TestClient, jobicy: FakeJobicy) -> None:
    added = client.post("/api/watchlist/feeds/jobicy")

    assert added.status_code == 201 and added.json()["name"] == "Jobicy"
    assert client.post("/api/watchlist/feeds/jobicy").status_code == 409
    assert [e["source"] for e in client.get("/api/watchlist").json()] == ["Jobicy"]


def test_a_search_adds_jobicy_postings_with_the_employer_and_a_credit_link_to_jobicy(
    client: TestClient, jobicy: FakeJobicy
) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    jobicy.jobs = [feed_job(9001, 3, "Applied AI Engineer"), feed_job(9002, 40, "Too Old")]

    search(client)

    postings = listed(client)
    assert set(postings) == {"Applied AI Engineer"}
    posting = postings["Applied AI Engineer"]
    assert (posting["source"], posting["employer"]) == ("Jobicy", "Northwind Labs")
    assert posting["credit_text"] == "via Jobicy"
    assert (
        posting["credit_url"]
        == posting["apply_url"]
        == "https://jobicy.com/jobs/9001-invented-role"
    )
    assert "tag=Applied+AI+Engineer" in jobicy.asked[0]
    assert "\nLocation: LATAM, Canada\n" in saved_text(posting["id"])


def test_postings_jobicy_says_have_closed_expire(client: TestClient, jobicy: FakeJobicy) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    jobicy.jobs = [feed_job(9001, 3, "Stays Open"), feed_job(9002, 3, "Gets Filled")]
    search(client)

    # Gone from the feed's newest list doesn't mean closed; Jobicy says which have.
    jobicy.jobs = []
    jobicy.closed = {9002}
    search(client)

    assert set(listed(client)) == {"Stays Open"}


def test_without_roles_jobicy_says_to_add_one(client: TestClient, jobicy: FakeJobicy) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE profiles SET roles = '{}'")

    search(client)

    [entry] = client.get("/api/watchlist").json()
    assert entry["failure"] == "Add a role to your Profile so Jobicy can be searched."
    assert jobicy.asked == []


def test_a_failed_status_check_keeps_the_new_postings(
    client: TestClient, jobicy: FakeJobicy
) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    jobicy.jobs = [feed_job(9001, 3, "Kept Anyway")]
    jobicy.status_down = True

    search(client)

    assert set(listed(client)) == {"Kept Anyway"}
    [entry] = client.get("/api/watchlist").json()
    assert entry["failure"] is None


def test_roles_past_jobicys_limit_are_named_on_the_entry(
    client: TestClient, jobicy: FakeJobicy
) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    roles = [f"Invented Role Number {n} With A Long Name" for n in range(6)]
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE profiles SET roles = %s", (roles,))

    search(client)

    [entry] = client.get("/api/watchlist").json()
    assert entry["failure"].startswith("Jobicy searched 3 of your 6 roles")


def test_jobicy_is_still_asked_about_postings_older_than_30_days(
    client: TestClient, jobicy: FakeJobicy
) -> None:
    client.post("/api/watchlist/feeds/jobicy")
    jobicy.jobs = [feed_job(9001, 3, "Held A While")]
    search(client)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE job_postings SET posted_on = current_date - 40")

    jobicy.jobs = []
    jobicy.closed = {9001}
    search(client)

    assert listed(client) == {}
