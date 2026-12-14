"""4dayweek.io as a job feed on the Watchlist: searched by the Profile's roles, asked which held
postings have closed, and every copy deleted at once if it withdraws access."""

from datetime import timedelta
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from job_copilot import sources
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB
from tests.test_search import TODAY, FakeSources, fake_sources, listed, saved_text, search
from tests.test_sources import ENGLISH

__all__ = ["fake_sources"]  # The fixture the searches below use.

API = "https://4dayweek.io/api/v2/jobs"


def feed_job(slug: str, days_old: int, title: str) -> dict[str, Any]:
    return {
        "slug": slug,
        "url": f"https://4dayweek.io/job/{slug}",
        "title": title,
        "description": f"**Build** retrieval systems with Python. {ENGLISH}",
        "schedule_type": "4_day_week",
        "hours_per_week_min": 32,
        "hours_per_week_max": 32,
        "work_arrangement": "remote",
        "locations": [{"country": "Germany", "is_primary": True}],
        "posted_at": f"{TODAY - timedelta(days=days_old)}T10:00:00Z",
        "company": {"name": "Northwind Labs"},
    }


class FakeFourDayWeek:
    """4dayweek.io's search and job pages, beside the fake Greenhouse Sources."""

    def __init__(self, fake_sources: FakeSources) -> None:
        self.fake_sources = fake_sources
        self.jobs: list[dict[str, Any]] = []
        self.gone: set[str] = set()
        self.asked: list[str] = []

    def fetch(self, url: str) -> Any:
        if not url.startswith(API):
            return self.fake_sources.fetch(url)
        self.asked.append(url)
        if url.startswith(f"{API}?"):
            return {"data": self.jobs, "has_more": False}
        slug = url.rsplit("/", 1)[1]
        if slug in self.gone:
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError(
                "Not found", request=request, response=httpx.Response(404, request=request)
            )
        return next(job for job in self.jobs if job["slug"] == slug)


@pytest.fixture
def fourdayweek(monkeypatch: pytest.MonkeyPatch, fake_sources: FakeSources) -> FakeFourDayWeek:
    fake = FakeFourDayWeek(fake_sources)
    monkeypatch.setattr(sources, "fetch_json", fake.fetch)
    monkeypatch.setattr(sources.FOURDAYWEEK, "poll_interval", timedelta(seconds=0))
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO profiles (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (SEEDED_USER_ID,)
        )
        conn.execute(
            "UPDATE profiles SET roles = %s WHERE user_id = %s",
            (["Applied AI Engineer"], SEEDED_USER_ID),
        )
    return fake


def test_a_search_adds_4dayweek_postings_credited_to_4dayweek(
    client: TestClient, fourdayweek: FakeFourDayWeek
) -> None:
    added = client.post("/api/watchlist/feeds/4dayweek")
    assert added.status_code == 201 and added.json()["name"] == "4dayweek.io"
    assert client.post("/api/watchlist/feeds/4dayweek").status_code == 409
    assert client.post("/api/watchlist/feeds/nowhere").status_code == 404
    fourdayweek.jobs = [
        feed_job("applied-ai-engineer-1", 3, "Applied AI Engineer"),
        # q matched a word somewhere in its description.
        feed_job("physician-2", 3, "Infectious Disease Physician"),
    ]

    search(client)

    assert set(listed(client)) == {"Applied AI Engineer"}
    posting = listed(client)["Applied AI Engineer"]
    assert (posting["source"], posting["employer"]) == ("4dayweek.io", "Northwind Labs")
    assert posting["credit_text"] == "via 4dayweek.io"
    assert (
        posting["credit_url"]
        == posting["apply_url"]
        == "https://4dayweek.io/job/applied-ai-engineer-1"
    )
    assert "\nSchedule: 4-day week, 32–32 hours a week\n" in saved_text(posting["id"])
    assert "q=Applied+AI+Engineer" in fourdayweek.asked[0]


def test_held_postings_4dayweek_no_longer_has_expire(
    client: TestClient, fourdayweek: FakeFourDayWeek
) -> None:
    client.post("/api/watchlist/feeds/4dayweek")
    fourdayweek.jobs = [
        feed_job("stays-open", 3, "Applied AI Engineer, Stays Open"),
        feed_job("gets-filled", 4, "Applied AI Engineer, Gets Filled"),
    ]
    search(client)

    # Gone from the newest list doesn't mean closed; each held job's page says.
    fourdayweek.gone = {"gets-filled"}
    search(client)

    assert set(listed(client)) == {"Applied AI Engineer, Stays Open"}
    # The oldest held posting is asked about first.
    pages = [url for url in fourdayweek.asked if not url.startswith(f"{API}?")]
    assert pages[-2:] == [f"{API}/gets-filled", f"{API}/stays-open"]


def test_deleting_4dayweek_copies_keeps_only_what_an_application_needs(
    client: TestClient, fourdayweek: FakeFourDayWeek
) -> None:
    client.post("/api/watchlist/feeds/4dayweek")
    fourdayweek.jobs = [
        feed_job("applied", 3, "Applied AI Engineer, Applied To"),
        feed_job("not-applied", 3, "Applied AI Engineer, Not Applied"),
    ]
    search(client)
    applied_id = listed(client)["Applied AI Engineer, Applied To"]["id"]
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO applications (user_id, job_posting_id, source, band, requirements,
                                         rubric_version)
               VALUES (%s, %s, '4dayweek.io', 'Strong', %s, 1)""",
            (SEEDED_USER_ID, applied_id, Jsonb([])),
        )

    assert client.get("/api/job-postings/from/4dayweek.io").json() == {"copies": 2}

    deleted = client.delete("/api/job-postings/from/4dayweek.io")

    assert deleted.json() == {"deleted": 1, "kept_for_applications": 1}
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            """SELECT title, employer, text, apply_url FROM job_postings
               WHERE user_id = %s AND source = '4dayweek.io'""",
            (SEEDED_USER_ID,),
        ).fetchall()
        matches = conn.execute(
            "SELECT count(*) FROM matches m JOIN job_postings p ON p.id = m.job_posting_id"
            " WHERE p.source = '4dayweek.io'"
        ).fetchone()
        remembered = conn.execute(
            "SELECT count(*) FROM deleted_postings WHERE source = '4dayweek.io'"
        ).fetchone()
    assert rows == [
        (
            "Applied AI Engineer, Applied To",
            "Northwind Labs",
            "Removed: 4dayweek.io's licence ended.",
            "https://4dayweek.io/job/applied",
        )
    ]
    assert matches == (0,) and remembered == (0,)
    assert client.get("/api/job-postings/from/4dayweek.io").json() == {"copies": 0}
    # Only a Source whose terms ask for it can have every copy deleted.
    assert client.delete("/api/job-postings/from/Greenhouse").status_code == 404
