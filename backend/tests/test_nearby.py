"""Nearby: postings in the same state or region as a chosen place, at most two per search.
Only model providers and Sources are faked."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from job_copilot import filter, worker
from tests.conftest import FakeProvider
from tests.test_filter import ENGLISH, facts, filter_posting, prefer
from tests.test_search import FakeBoards, boards, job, listed, search, watch  # noqa: F401

AUSTIN = "Austin, Texas"
DALLAS = "Dallas, Texas, United States"


@pytest.mark.parametrize(
    ("preferred", "location", "nearby"),
    [
        ([AUSTIN], DALLAS, "Dallas, Texas, United States"),
        ([AUSTIN], "Austin, Texas, United States", None),
        (["Texas"], DALLAS, None),
        (["Lisbon, Portugal"], "Porto, Portugal", "Porto, Portugal"),
    ],
)
def test_a_posting_in_the_same_state_or_region_as_a_chosen_city_is_nearby(
    preferred: list[str], location: str, nearby: str | None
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

    assert (decision.passed, decision.nearby) == (True, nearby)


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
    boards: FakeBoards,  # noqa: F811
) -> None:
    prefer(client, location_places=[AUSTIN])
    watch(client, boards, "northwindlabs", "Northwind Labs")
    boards.jobs["northwindlabs"] = [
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
        "Nearby (Dallas, Texas, United States): this search's 2 Nearby postings are already shown"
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
