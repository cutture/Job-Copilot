"""Nearby: postings in the same state or region as a chosen place, at most two per search.
Only model providers and Sources are faked."""

from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import filter, worker
from tests.conftest import TEST_DB, FakeProvider
from tests.test_filter import ENGLISH, facts, filter_posting, prefer
from tests.test_search import FakeSources, fake_sources, job, listed, search, watch  # noqa: F401

AUSTIN = "Austin, Texas"
DALLAS = "Dallas, Texas, United States"


@pytest.mark.parametrize(
    ("preferred", "location", "passed", "nearby"),
    [
        ([AUSTIN], DALLAS, True, "Dallas, Texas, United States"),
        (["Austin, Texas, US"], DALLAS, True, "Dallas, Texas, United States"),
        ([AUSTIN], "Austin, Texas, United States", True, None),
        (["Texas"], DALLAS, True, None),
        # A region or country with its country isn't a city with its region.
        (["Texas, US"], "Seattle, Washington, United States", False, None),
        (["Austin, US"], DALLAS, False, None),
        (["Lisbon, Portugal"], "Porto, Portugal", False, None),
    ],
)
def test_a_posting_in_the_same_state_or_region_as_a_chosen_city_is_nearby(
    preferred: list[str], location: str, passed: bool, nearby: str | None
) -> None:
    posting = filter.PostingFacts.model_validate(
        {
            "title": "Engineer",
            "posting_type": "employment",
            "work_arrangement": "on_site",
            "locations": [location],
        }
    )
    preferences = {
        "work_type": "employment_and_freelance",
        "location_places": preferred,
        "location_arrangements": [],
        "min_pay": [],
    }

    decision = filter.decide(posting, preferences)

    assert (decision.passed, decision.nearby_place) == (passed, nearby)


def test_a_posting_in_another_state_or_a_remote_one_is_never_nearby(
    client: TestClient, provider: FakeProvider
) -> None:
    prefer(client, location_places=[AUSTIN])

    elsewhere = filter_posting(
        client, provider, facts(work_arrangement="on_site", locations=["Seattle, Washington, US"])
    )
    remote = filter_posting(client, provider, facts(work_arrangement="remote"))

    assert (elsewhere["status"], elsewhere["nearby"]) == ("filtered", False)
    assert (remote["status"], remote["nearby"]) == ("received", False)


def test_a_search_shows_two_nearby_postings_and_files_the_rest_with_the_reason(
    client: TestClient,
    provider: FakeProvider,
    fake_sources: FakeSources,  # noqa: F811
) -> None:
    prefer(client, location_places=[AUSTIN])
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [
        job(1, 3, "Oldest Engineer"),
        job(2, 1, "Newest Engineer"),
        job(3, 2, "Middle Engineer"),
    ]
    provider.text = facts(work_arrangement="on_site", locations=[DALLAS])

    search(client)

    postings = listed(client)
    shown = {title for title, p in postings.items() if p["nearby"]}
    assert shown == {"Newest Engineer", "Middle Engineer"}
    oldest: dict[str, Any] = postings["Oldest Engineer"]
    assert oldest["status"] == "filtered"
    assert oldest["filter_reason"] == (
        "Nearby (Dallas, Texas, United States): this search's 2 Nearby postings are already "
        "shown. Add Dallas, Texas, United States to your Location Preference to see every "
        "posting there."
    )


def test_a_pasted_nearby_posting_is_labelled_but_never_counted_against_a_search(
    client: TestClient, provider: FakeProvider
) -> None:
    prefer(client, location_places=[AUSTIN])
    provider.text = facts(work_arrangement="on_site", locations=[DALLAS])
    ids = [client.post("/api/job-postings", json={"text": ENGLISH}).json()["id"] for _ in range(3)]

    while worker.run_once():
        pass

    pasted = [p for p in client.get("/api/job-postings").json() if p["id"] in ids]
    # All three pass the Filter, labelled Nearby; none is filed away by a search's limit.
    assert [(p["status"] != "filtered", p["nearby"]) for p in pasted] == [(True, True)] * 3


def test_an_expired_nearby_posting_no_longer_takes_one_of_its_searchs_places(
    client: TestClient,
    provider: FakeProvider,
    fake_sources: FakeSources,  # noqa: F811
) -> None:
    prefer(client, location_places=[AUSTIN])
    watch(client, fake_sources, "northwindlabs", "Northwind Labs")
    fake_sources.jobs["northwindlabs"] = [job(1, 1, "First Engineer"), job(2, 2, "Second Engineer")]
    provider.text = facts(work_arrangement="on_site", locations=[DALLAS])
    search(client)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        search_id = conn.execute("SELECT search_id FROM job_postings LIMIT 1").fetchone()
        conn.execute("UPDATE job_postings SET expired_at = now() WHERE title = 'First Engineer'")
        # A third posting from the same search, Filtered after the first expired.
        [new_id] = conn.execute(
            """INSERT INTO job_postings (user_id, source, title, text, status, search_id)
               SELECT user_id, source, 'Third Engineer', text, 'queued', search_id
               FROM job_postings WHERE title = 'Second Engineer' RETURNING id"""
        ).fetchone()  # type: ignore[misc]
        conn.execute(
            "INSERT INTO jobs (user_id, kind, payload) SELECT user_id, 'process_posting', "
            "jsonb_build_object('job_posting_id', id::text) FROM job_postings WHERE id = %s",
            (new_id,),
        )
    assert search_id is not None

    while worker.run_once():
        pass

    third = next(p for p in client.get("/api/job-postings").json() if p["id"] == str(new_id))
    assert third["nearby"] is True
