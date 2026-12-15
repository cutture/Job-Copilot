"""The shared Source adapter contract, run against every adapter with saved responses."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from job_copilot import sources

SAVED = Path(__file__).parent / "saved_responses"
# A careers URL for each employer's Source, with invented saved responses.
CAREERS_URLS = {
    "Greenhouse": "https://job-boards.greenhouse.io/northwindlabs",
    "Ashby": "https://jobs.ashbyhq.com/northwind-labs",
    "Lever": "https://jobs.lever.co/northwind-labs",
    "Workable": "https://apply.workable.com/northwind-labs/",
    "Recruitee": "https://northwind-labs.recruitee.com/",
}
ASHBY_ID = "00000000-0000-4000-8000-00000000500"
LEVER_ID = "00000000-0000-4000-8000-00000000600"
FDW = "applied-ai-engineer-at-northwind-labs-8001"
FDW2 = "ml-platform-engineer-at-example-co-8002"
GONE = "data-engineer-at-example-co-8003"
# The posting dates in each adapter's saved responses, by posting ID.
POSTED = {
    "Greenhouse": {"4001": date(2026, 10, 28), "4002": None},
    "Ashby": {f"{ASHBY_ID}1": date(2026, 11, 24), f"{ASHBY_ID}2": None},
    "Lever": {f"{LEVER_ID}1": date(2026, 11, 18), f"{LEVER_ID}2": None},
    "Workable": {"NW5001AA": date(2026, 11, 26), "NW5002BB": None},
    "Recruitee": {"7001": date(2026, 11, 25), "7002": None},
    "Jobicy": {"9001": date(2026, 11, 20), "9002": None},
    "4dayweek.io": {FDW: date(2026, 11, 27), FDW2: None},
}
# What each job feed is asked about, and which of those it says have closed.
STATUS = {
    # "unknown" isn't closed.
    "Jobicy": (["9001", "9002", "9005", "4001"], {"9002"}),
    # Past its expiry date, or gone (not found).
    "4dayweek.io": ([FDW, FDW2, GONE], {FDW2, GONE}),
}
# Enough plain English for Filter's local language check.
ENGLISH = "You will work with the team on the evaluation of our models for customers."
# A job feed is searched by the Profile's roles.
ROLES = ["Applied AI Engineer"]


def saved(source: str) -> Any:
    def fetch(url: str) -> Any:
        folder = SAVED / source.lower()
        if "/status" in url:
            name = "status.json"
        elif "/api/v2/jobs/" in url:
            # 4dayweek.io answers each held job on its own page, or 404 once it's gone.
            name = f"{url.rsplit('/', 1)[1]}.json"
            if not (folder / name).exists():
                request = httpx.Request("GET", url)
                raise httpx.HTTPStatusError(
                    "Not found", request=request, response=httpx.Response(404, request=request)
                )
        else:
            # Greenhouse answers its employer's name apart from its jobs; the others list jobs only.
            names_itself = (folder / "board.json").exists()
            name = "board.json" if names_itself and "/jobs" not in url else "jobs.json"
        return json.loads((folder / name).read_text(encoding="utf-8"))

    return fetch


def source_of(adapter: sources.Adapter) -> sources.Source:
    """The adapter's invented saved Source: from a careers URL, or the feed's own."""
    if adapter.reads_careers_urls:
        source = sources.find_source(CAREERS_URLS[adapter.source])
        assert source is not None
        return source
    return {"Jobicy": sources.JOBICY.SOURCE, "4dayweek.io": sources.FOURDAYWEEK.SOURCE}[
        adapter.source
    ]


@pytest.fixture(params=sorted(sources.ADAPTERS))
def adapter(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> sources.Adapter:
    source: str = request.param
    monkeypatch.setattr(sources, "fetch_json", saved(source))
    return sources.adapter_for(source)


def test_every_adapter_has_saved_responses_and_a_careers_url_when_it_reads_one() -> None:
    assert set(sources.ADAPTERS) == set(POSTED)
    assert set(CAREERS_URLS) == {s for s, a in sources.ADAPTERS.items() if a.reads_careers_urls}


def test_an_adapter_declares_its_rules(adapter: sources.Adapter) -> None:
    assert adapter.date_field
    assert adapter.poll_interval.total_seconds() > 0
    assert adapter.credit_text
    assert adapter.apply_url_field
    assert isinstance(adapter.expires_when_missing, bool)


def test_an_adapter_reads_its_source_and_credit_link(adapter: sources.Adapter) -> None:
    source = source_of(adapter)

    assert source.adapter_name == adapter.source
    if adapter.reads_careers_urls:
        assert adapter.employer_name(source) == "Northwind Labs"
    assert adapter.credit_url(source).startswith("https://")


def test_an_adapter_normalises_postings(adapter: sources.Adapter) -> None:
    postings = adapter.postings(source_of(adapter), ROLES)

    assert {p.external_id: p.posted_on for p in postings} == POSTED[adapter.source]
    for posting in postings:
        assert posting.title and posting.location
        assert posting.location in posting.text and posting.title in posting.text
        # No markup or entities survive, while text that only mentions a tag does.
        assert not re.search(r"</?(p|li|ul|div|br|strong)\b|&(amp|lt|gt);", posting.text)
        assert posting.apply_url.startswith("https://")
        assert (posting.credit_url or adapter.credit_url(source_of(adapter))).startswith("https://")


def test_an_adapter_says_which_postings_have_closed(adapter: sources.Adapter) -> None:
    asked, closed = STATUS.get(adapter.source, (["9001", "4001"], set()))

    # An employer's Source closes postings by leaving them off its list; a feed is asked.
    assert adapter.closed(asked) == closed


def test_jobicy_dates_postings_by_pubdate_keeps_apply_on_jobicy_and_credits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Jobicy"))

    postings = {p.external_id: p for p in sources.JOBICY.postings(sources.JOBICY.SOURCE, ROLES)}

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
    assert "\nUse <template> tags well.\n" in first.text
    assert sources.JOBICY.poll_interval.total_seconds() >= 3600


def test_jobicy_is_asked_for_the_profiles_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fetch(url: str) -> Any:
        asked.append(url)
        return {"jobs": []}

    monkeypatch.setattr(sources, "fetch_json", fetch)
    sources.JOBICY.postings(sources.JOBICY.SOURCE, ["GenAI Engineer", 'ML, "Ops"', " "])

    assert asked == ["https://jobicy.com/api/jobs?count=50&tag=GenAI+Engineer%2C+ML+Ops"]
    with pytest.raises(ValueError):
        sources.JOBICY.postings(sources.JOBICY.SOURCE, [])


def test_the_greenhouse_posting_date_is_first_published_never_updated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Greenhouse"))
    source = sources.find_source(CAREERS_URLS["Greenhouse"])
    assert source is not None

    posted = {p.external_id: p.posted_on for p in sources.GREENHOUSE.postings(source)}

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
    found = sources.find_source(url)

    assert found is not None
    assert (found.adapter_name, found.token, found.api_host) == ("Greenhouse", token, api_host)


@pytest.mark.parametrize(
    "url",
    [
        "https://careers.example.com/jobs",
        "https://jobs.ashbyhq.com/",
        "http://jobs.lever.co/northwind-labs",
        "https://jobs.lever.co.example.com/northwind-labs",
        "https://www.workable.com/",
        "https://jobs.workable.com/northwind-labs",
        "https://www.recruitee.com/",
        "https://careers.northwind.example.com/o/machine-learning-engineer",
        "https://northwind.recruitee.com.example.com/",
        "http://boards.greenhouse.io/northwindlabs",
        "https://boards.greenhouse.io.example.com/northwindlabs",
        "https://boards.greenhouse.io/",
        "https://boards.greenhouse.io/../admin",
        "not a url",
    ],
)
def test_other_urls_are_unsupported(url: str) -> None:
    assert sources.find_source(url) is None


@pytest.mark.parametrize(
    ("url", "source", "token", "api_host"),
    [
        ("https://jobs.ashbyhq.com/northwind-labs", "Ashby", "northwind-labs", "api.ashbyhq.com"),
        (
            "https://jobs.ashbyhq.com/northwind-labs/00000000-0000-4000-8000-000000005001",
            "Ashby",
            "northwind-labs",
            "api.ashbyhq.com",
        ),
        ("https://jobs.lever.co/northwind-labs?team=AI", "Lever", "northwind-labs", "api.lever.co"),
        ("https://jobs.eu.lever.co/northwind-labs", "Lever", "northwind-labs", "api.eu.lever.co"),
    ],
)
def test_ashby_and_lever_careers_urls_are_recognised(
    url: str, source: str, token: str, api_host: str
) -> None:
    found = sources.find_source(url)

    assert found is not None
    assert (found.adapter_name, found.token, found.api_host) == (source, token, api_host)


def test_an_employers_name_comes_tidied_from_its_careers_url() -> None:
    def name(token: str) -> str:
        return sources.LEVER.employer_name(sources.Source("Lever", "api.lever.co", token))

    assert name("northwind-labs") == "Northwind Labs"
    assert name("NorthwindLabs") == "NorthwindLabs"
    assert name("northwindlabs") == "northwindlabs"


def test_the_ashby_posting_date_is_published_at_never_updated_at_and_unlisted_jobs_are_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Ashby"))
    source = sources.find_source(CAREERS_URLS["Ashby"])
    assert source is not None

    postings = {p.external_id: p for p in sources.ASHBY.postings(source)}

    # ...5002 has only updatedAt, and ...5003 isn't listed.
    assert {i: p.posted_on for i, p in postings.items()} == POSTED["Ashby"]
    first = postings[f"{ASHBY_ID}1"]
    assert first.apply_url.startswith("https://jobs.ashbyhq.com/northwind-labs/")
    assert first.text.split("\n")[:5] == [
        "Applied AI Engineer",
        "Location: London (England, United Kingdom); SF Office (San Francisco, California, "
        "United States)",
        "Workplace: Hybrid",
        "Type: Full-time",
        "Salary: £90K - £120K",
    ]
    assert "\nUse <template> tags well." in first.text
    # Pay the employer chose not to show stays out.
    assert "Salary" not in postings[f"{ASHBY_ID}2"].text


def test_the_lever_posting_date_is_created_at_never_updated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Lever"))
    source = sources.find_source(CAREERS_URLS["Lever"])
    assert source is not None

    postings = {p.external_id: p for p in sources.LEVER.postings(source)}

    assert {i: p.posted_on for i, p in postings.items()} == POSTED["Lever"]
    first = postings[f"{LEVER_ID}1"]
    assert first.apply_url == f"https://jobs.lever.co/northwind-labs/{LEVER_ID}1"
    assert first.text.split("\n") == [
        "Machine Learning Engineer",
        "Location: Berlin; San Francisco, California",
        "Workplace: Hybrid",
        "Type: Full-time",
        "Salary: 120,000–160,000 EUR a year",
        "Train and ship models & evals.",
        "What you'll do",
        "Ship evaluation suites",
        "Own training pipelines",
        "Visa sponsorship is available. Use <template> tags well.",
    ]
    # Without allLocations, the posting's one location is used.
    assert postings[f"{LEVER_ID}2"].text.split("\n")[1] == "Location: Remote"


@pytest.mark.parametrize(
    ("url", "source", "token"),
    [
        ("https://apply.workable.com/northwind-labs/", "Workable", "northwind-labs"),
        ("https://apply.workable.com/northwind-labs/j/NW5001AA/", "Workable", "northwind-labs"),
        ("https://northwind-labs.workable.com/", "Workable", "northwind-labs"),
        ("https://northwind-labs.recruitee.com/", "Recruitee", "northwind-labs"),
        ("https://northwind-labs.recruitee.com/o/platform-engineer", "Recruitee", "northwind-labs"),
    ],
)
def test_workable_and_recruitee_careers_urls_are_recognised(
    url: str, source: str, token: str
) -> None:
    found = sources.find_source(url)

    assert found is not None
    assert (found.adapter_name, found.token) == (source, token)


def test_workable_dates_by_published_on_and_leaves_hidden_locations_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Workable"))
    source = sources.find_source(CAREERS_URLS["Workable"])
    assert source is not None

    postings = {p.external_id: p for p in sources.WORKABLE.postings(source)}

    # NW5002BB has only created_at, so its date isn't provided.
    assert {i: p.posted_on for i, p in postings.items()} == POSTED["Workable"]
    first = postings["NW5001AA"]
    assert first.apply_url == "https://apply.workable.com/j/NW5001AA"
    assert first.text.split("\n") == [
        "Applied AI Engineer",
        "Location: London, England, United Kingdom; San Francisco, California, United States",
        "Type: Full-time",
        f"Build retrieval systems & evals. {ENGLISH}",
        "Use <template> tags well.",
    ]
    # A remote job whose only location is hidden reads as remote.
    assert postings["NW5002BB"].text.split("\n")[1:3] == ["Location: Remote", "Workplace: Remote"]
    assert "Paris" not in postings["NW5002BB"].text


def test_recruitee_dates_by_published_at_never_updated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("Recruitee"))
    source = sources.find_source(CAREERS_URLS["Recruitee"])
    assert source is not None

    postings = {p.external_id: p for p in sources.RECRUITEE.postings(source)}

    # 7002 has only created and updated dates; 7003 isn't published.
    assert {i: p.posted_on for i, p in postings.items()} == POSTED["Recruitee"]
    first = postings["7001"]
    assert first.apply_url == "https://northwind-labs.recruitee.com/o/machine-learning-engineer"
    assert first.text.split("\n") == [
        "Machine Learning Engineer",
        "Location: Berlin, Germany; San Francisco, California, United States",
        "Workplace: Hybrid",
        "Type: Full-time, permanent",
        "Salary: 60,000–80,000 EUR a year",
        f"Train and ship models & evals. {ENGLISH}",
        "Python",
        "Use <template> tags well.",
    ]
    second = postings["7002"].text.split("\n")
    assert second[1:4] == ["Location: Remote", "Workplace: Remote", "Type: Part-time, fixed term"]


def test_an_older_workable_careers_url_is_credited_to_its_current_page() -> None:
    source = sources.find_source("https://northwind-labs.workable.com/")
    assert source is not None

    # northwind-labs.workable.com redirects to this page.
    assert sources.WORKABLE.credit_url(source) == "https://apply.workable.com/northwind-labs/"


def test_4dayweek_is_asked_once_per_role_for_at_most_five_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def fetch(url: str) -> Any:
        asked.append(url)
        return saved("4dayweek.io")(url)

    monkeypatch.setattr(sources, "fetch_json", fetch)
    roles = ["Applied AI Engineer", "ML Engineer", "ML Engineer", "A", "B", "C", "D"]

    postings = sources.FOURDAYWEEK.postings(sources.FOURDAYWEEK.SOURCE, roles)

    # The repeated role is asked once; the sixth distinct role isn't asked.
    assert len(asked) == 5
    assert all(
        "posted_after=15" in url and "sort=date" in url and "limit=100" in url and "page=1" in url
        for url in asked
    )
    assert "q=Applied+AI+Engineer" in asked[0]
    # Every call answers the same jobs, so each is kept once.
    assert len(postings) == 2
    assert sources.FOURDAYWEEK.note(roles) is not None
    assert sources.FOURDAYWEEK.note(roles[:3]) is None
    with pytest.raises(ValueError):
        sources.FOURDAYWEEK.postings(sources.FOURDAYWEEK.SOURCE, [])


def test_4dayweek_dates_by_posted_at_states_the_schedule_and_credits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sources, "fetch_json", saved("4dayweek.io"))

    postings = {
        p.external_id: p for p in sources.FOURDAYWEEK.postings(sources.FOURDAYWEEK.SOURCE, ROLES)
    }

    # 8003 has passed its expiry date and 8004 leaves 4dayweek.io to apply.
    assert {i: p.posted_on for i, p in postings.items()} == POSTED["4dayweek.io"]
    first = postings[FDW]
    assert first.apply_url == first.credit_url == f"https://4dayweek.io/job/{FDW}"
    assert first.employer == "Northwind Labs"
    assert first.text.split("\n") == [
        "Applied AI Engineer",
        "Location: Berlin, Germany; Amsterdam, Netherlands",
        "Workplace: Hybrid",
        "Schedule: 4-day week, 32–32 hours a week",
        "Salary: 90,000–120,000 EUR a year",
        "About the role",
        f"Build retrieval systems & evals. {ENGLISH}",
        "What you'll use",
        "- Python",
        "- Use <template> tags well.",
    ]
    second = postings["ml-platform-engineer-at-example-co-8002"].text.split("\n")
    assert second[1:4] == [
        "Location: Remote",
        "Workplace: Remote",
        "Schedule: reduced hours, 28–32 hours a week",
    ]
    assert not any(line.startswith("Salary:") for line in second)


def test_4dayweek_counts_only_not_found_as_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def down(url: str) -> Any:
        asked.append(url)
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError(
            "Busy", request=request, response=httpx.Response(429, request=request)
        )

    monkeypatch.setattr(sources, "fetch_json", down)
    held = [f"job-{n}" for n in range(40)]

    assert sources.FOURDAYWEEK.closed(held) == set()
    # At most 30 a search, in the order given (oldest first).
    assert len(asked) == 30 and asked[0].endswith("/job-0")


def test_4dayweek_reads_up_to_three_pages_per_role_while_more_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def endless(url: str) -> Any:
        asked.append(url)
        return {"data": [], "has_more": True}

    monkeypatch.setattr(sources, "fetch_json", endless)

    sources.FOURDAYWEEK.postings(sources.FOURDAYWEEK.SOURCE, ["Applied AI Engineer", "ML Engineer"])

    assert [url.rsplit("page=", 1)[1] for url in asked] == ["1", "2", "3", "1", "2", "3"]


def test_one_lookup_gives_a_sources_adapter() -> None:
    assert sources.adapter_for("Greenhouse") is sources.GREENHOUSE
    assert sources.adapter_for("Jobicy") is sources.JOBICY
    with pytest.raises(KeyError):
        sources.adapter_for("Nowhere")
