"""Location filter tests for Ashby and Lever: every place an employer lists reaches Filter, so
a posting whose second location is a preferred place isn't set aside."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from job_copilot import rating, sources
from job_copilot.filter import FILTER_MODEL
from tests.conftest import FakeProvider
from tests.test_filter import facts, prefer
from tests.test_rating import answer
from tests.test_search import listed, search
from tests.test_sources import CAREERS_URLS, SAVED

NOW = datetime.now(UTC)


def fresh_listing(source: str) -> Any:
    """The saved listing with every posting published today, so the Search Window keeps them."""
    listing = json.loads((SAVED / source.lower() / "jobs.json").read_text(encoding="utf-8"))
    field = sources.ADAPTERS[source].date_field
    jobs = (listing.get("jobs") or listing["offers"]) if isinstance(listing, dict) else listing
    for job in jobs:
        # Each date in the format its Source uses: Lever's are milliseconds, the others' text.
        stamp = int(NOW.timestamp() * 1000) if source == "Lever" else NOW.isoformat()
        job[field] = stamp
    return listing


@pytest.mark.parametrize(
    ("source", "title", "first_place"),
    [
        ("Ashby", "Applied AI Engineer", "London, England, United Kingdom"),
        ("Lever", "Machine Learning Engineer", "Berlin, Germany"),
        ("Workable", "Applied AI Engineer", "London, England, United Kingdom"),
        ("Recruitee", "Machine Learning Engineer", "Berlin, Germany"),
    ],
)
def test_a_posting_whose_second_location_is_preferred_passes_filter(
    client: TestClient,
    provider: FakeProvider,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    title: str,
    first_place: str,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", lambda url: fresh_listing(source))
    monkeypatch.setattr(sources.ADAPTERS[source], "poll_interval", timedelta(seconds=0))
    prefer(client, location_arrangements=["hybrid", "on_site"], location_places=["San Francisco"])
    added = client.post("/api/watchlist", json={"url": CAREERS_URLS[source]})
    assert added.status_code == 201 and added.json()["name"] == "Northwind Labs"
    office = ["San Francisco, California, United States"]
    provider.answers = {
        FILTER_MODEL: facts(work_arrangement="hybrid", locations=[first_place, *office]),
        rating.RATING_MODEL: json.dumps(answer()),
    }

    search(client)

    filter_texts = [
        r["messages"][-1]["content"] for r in provider.received if r["model"] == FILTER_MODEL
    ]
    seen = next(text for text in filter_texts if title in text)
    assert "San Francisco" in seen and first_place.split(",")[0] in seen
    assert listed(client)[title]["status"] != "filtered"
