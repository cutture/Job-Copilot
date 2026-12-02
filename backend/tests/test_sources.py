"""The shared Source adapter contract, run against every adapter with saved responses."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from job_copilot import sources

SAVED = Path(__file__).parent / "saved_responses"
# A careers URL for each employer board's invented saved board.
CAREERS_URLS = {"Greenhouse": "https://job-boards.greenhouse.io/northwindlabs"}
# The posting dates in each adapter's saved responses, by posting ID.
POSTED = {
    "Greenhouse": {"4001": date(2026, 10, 28), "4002": None},
    "Jobicy": {"9001": date(2026, 11, 20), "9002": None},
}
# A job feed is searched by the Profile's roles.
ROLES = ["Applied AI Engineer"]


def saved(source: str) -> Any:
    def fetch(url: str) -> Any:
        if "/status" in url:
            name = "status.json"
        else:
            name = "jobs.json" if "/jobs" in url else "board.json"
        return json.loads((SAVED / source.lower() / name).read_text(encoding="utf-8"))

    return fetch


def board_of(adapter: sources.Adapter) -> sources.Board:
    """The adapter's invented saved board: from a careers URL, or the feed's own."""
    if adapter.reads_careers_urls:
        board = sources.find_board(CAREERS_URLS[adapter.source])
        assert board is not None
        return board
    return sources.JOBICY.BOARD


@pytest.fixture(params=sorted(sources.ADAPTERS))
def adapter(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> sources.Adapter:
    source: str = request.param
    monkeypatch.setattr(sources, "fetch_json", saved(source))
    return sources.ADAPTERS[source]


def test_every_adapter_has_saved_responses_and_a_careers_url_when_it_reads_one() -> None:
    assert set(sources.ADAPTERS) == set(POSTED)
    assert set(CAREERS_URLS) == {s for s, a in sources.ADAPTERS.items() if a.reads_careers_urls}


def test_an_adapter_declares_its_rules(adapter: sources.Adapter) -> None:
    assert adapter.date_field
    assert adapter.poll_interval.total_seconds() > 0
    assert adapter.credit_text
    assert adapter.apply_url_field
    assert isinstance(adapter.expires_when_missing, bool)


def test_an_adapter_reads_its_board_and_credit_link(adapter: sources.Adapter) -> None:
    board = board_of(adapter)

    assert board.source == adapter.source
    if adapter.reads_careers_urls:
        assert adapter.employer_name(board) == "Northwind Labs"
    assert adapter.credit_url(board).startswith("https://")


def test_an_adapter_normalises_postings(adapter: sources.Adapter) -> None:
    postings = adapter.postings(board_of(adapter), ROLES)

    assert {p.external_id: p.posted_on for p in postings} == POSTED[adapter.source]
    for posting in postings:
        assert posting.title and posting.location
        assert posting.location in posting.text and posting.title in posting.text
        assert (
            "<" not in posting.text and "&amp;" not in posting.text and "&lt;" not in posting.text
        )
        assert posting.apply_url.startswith("https://")
        assert (posting.credit_url or adapter.credit_url(board_of(adapter))).startswith("https://")


def test_an_adapter_says_which_postings_have_closed(adapter: sources.Adapter) -> None:
    closed = adapter.closed(["9001", "9002", "9005", "4001"])

    # A board's postings close by leaving its list; a feed is asked, and "unknown" isn't closed.
    assert closed == (set() if adapter.expires_when_missing else {"9002"})


def test_jobicy_dates_postings_by_pubdate_keeps_apply_on_jobicy_and_credits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Jobicy"))

    postings = {p.external_id: p for p in sources.JOBICY.postings(sources.JOBICY.BOARD, ROLES)}

    assert sources.JOBICY.date_field == "pubDate"
    # 9002 has only an updated date, so its date isn't provided; 9003 leaves Jobicy to apply,
    # and 9004 has passed its expiry date.
    assert set(postings) == {"9001", "9002"}
    first = postings["9001"]
    assert first.apply_url == first.credit_url == "https://jobicy.com/jobs/9001-applied-ai-engineer"
    assert first.employer == "Northwind Labs"
    assert first.text.split("\n")[:5] == [
        "Applied AI Engineer",
        "Location: Europe",
        "Type: Full-Time",
        "Level: Senior",
        "Salary: 90,000–125,000 EUR a year",
    ]
    assert sources.JOBICY.poll_interval.total_seconds() >= 3600


def test_jobicy_is_asked_for_the_profiles_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fetch(url: str) -> Any:
        asked.append(url)
        return {"jobs": []}

    monkeypatch.setattr(sources, "fetch_json", fetch)
    sources.JOBICY.postings(sources.JOBICY.BOARD, ["GenAI Engineer", 'ML, "Ops"', " "])

    assert asked == ["https://jobicy.com/api/jobs?count=50&tag=GenAI+Engineer%2C+ML+Ops"]
    with pytest.raises(ValueError):
        sources.JOBICY.postings(sources.JOBICY.BOARD, [])


def test_the_greenhouse_posting_date_is_first_published_never_updated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Greenhouse"))
    board = sources.find_board(CAREERS_URLS["Greenhouse"])
    assert board is not None

    posted = {p.external_id: p.posted_on for p in sources.GREENHOUSE.postings(board)}

    assert sources.GREENHOUSE.date_field == "first_published"
    # 4002 has only updated_at, so its date isn't provided.
    assert posted == {"4001": date(2026, 10, 28), "4002": None}


@pytest.mark.parametrize(
    ("url", "token", "api_host"),
    [
        ("https://boards.greenhouse.io/northwindlabs", "northwindlabs", "boards-api.greenhouse.io"),
        (
            "https://job-boards.greenhouse.io/northwindlabs/jobs/4001?gh_src=x",
            "northwindlabs",
            "boards-api.greenhouse.io",
        ),
        (
            "https://job-boards.eu.greenhouse.io/northwindlabs",
            "northwindlabs",
            "boards-api.eu.greenhouse.io",
        ),
        (
            "https://boards.greenhouse.io/embed/job_board?for=northwindlabs",
            "northwindlabs",
            "boards-api.greenhouse.io",
        ),
    ],
)
def test_greenhouse_careers_urls_are_recognised(url: str, token: str, api_host: str) -> None:
    board = sources.find_board(url)

    assert board is not None
    assert (board.source, board.token, board.api_host) == ("Greenhouse", token, api_host)


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.lever.co/northwindlabs",
        "https://careers.example.com/jobs",
        "http://boards.greenhouse.io/northwindlabs",
        "https://boards.greenhouse.io.example.com/northwindlabs",
        "https://boards.greenhouse.io/",
        "https://boards.greenhouse.io/../admin",
        "not a url",
    ],
)
def test_other_urls_are_unsupported(url: str) -> None:
    assert sources.find_board(url) is None
