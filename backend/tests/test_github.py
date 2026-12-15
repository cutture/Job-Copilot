"""Public GitHub repositories as Evidence, and newly Confirmed Evidence marking Matches."""

from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from job_copilot import github
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB


def repo(name: str, **details: Any) -> dict[str, Any]:
    return {
        "name": name,
        "full_name": f"invented-person/{name}",
        "description": "Hybrid retrieval over PDFs",
        "language": "Python",
        "topics": ["rag", "llm"],
        "pushed_at": "2026-10-03T09:00:00Z",
        "fork": False,
        "private": False,
        **details,
    }


@pytest.fixture
def repos(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Stands in for GitHub's public API, recording each username asked for."""
    listed: list[dict[str, Any]] = [repo("rag-search")]

    def fetch(username: str) -> list[dict[str, Any]]:
        if username == "nobody-here":
            raise github.NoSuchUser
        return listed

    monkeypatch.setattr(github, "fetch_repos", fetch)
    return listed


def github_items(profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in profile["evidence"] if item["origin"] == "github"]


def test_each_public_repository_becomes_an_unconfirmed_item(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    repos += [
        repo("forked", fork=True),
        repo("hidden", private=True),
        repo("bare", description=None),
    ]

    profile = client.post("/api/github", json={"username": "@invented-person"}).json()

    assert profile["github_username"] == "invented-person"
    assert [(i["text"], i["confirmed"]) for i in github_items(profile)] == [
        (
            "GitHub project rag-search: Hybrid retrieval over PDFs. Language: Python. "
            "Topics: rag, llm. Last updated Oct 2026.",
            False,
        ),
        (
            "GitHub project bare (no description). Language: Python. Topics: rag, llm. "
            "Last updated Oct 2026.",
            False,
        ),
    ]


def test_a_username_is_checked_before_github_is_asked(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    for bad in ("../orgs/x", "two words", "-dash", "a" * 40):
        assert client.post("/api/github", json={"username": bad}).status_code == 422, bad
    missing = client.post("/api/github", json={"username": "nobody-here"})
    assert missing.status_code == 422
    assert missing.json()["detail"] == (
        "GitHub has no user named nobody-here. Check the username's spelling, then Connect again."
    )


def test_github_unavailable_says_to_try_later(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def limited(username: str) -> list[dict[str, Any]]:
        raise github.Unavailable

    monkeypatch.setattr(github, "fetch_repos", limited)
    response = client.post("/api/github", json={"username": "invented-person"})
    assert response.status_code == 503 and "try again later" in response.json()["detail"]


def test_refresh_adds_new_repositories_but_never_a_deleted_or_edited_one_again(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    repos.append(repo("agent-kit"))
    [first, second] = github_items(
        client.post("/api/github", json={"username": "invented-person"}).json()
    )
    client.patch(f"/api/evidence/{first['id']}", json={"text": "My own words about it"})
    client.delete(f"/api/evidence/{second['id']}")
    repos.append(repo("eval-harness"))

    refreshed = github_items(client.post("/api/github/refresh").json())

    assert [i["text"][:30] for i in refreshed] == [
        "My own words about it",
        "GitHub project eval-harness: H",
    ]


def test_disconnecting_keeps_confirmed_items_and_drops_unconfirmed(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    repos.append(repo("agent-kit"))
    [kept, _] = github_items(
        client.post("/api/github", json={"username": "invented-person"}).json()
    )
    client.patch(f"/api/evidence/{kept['id']}", json={"confirmed": True})

    profile = client.delete("/api/github").json()

    assert profile["github_username"] is None
    assert [i["id"] for i in github_items(profile)] == [kept["id"]]
    assert client.post("/api/github/refresh").status_code == 409


def match(requirements: list[tuple[str, str]], *, applied: bool = False) -> str:
    """An invented rated Match with these Requirements and results."""
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        [posting_id] = conn.execute(  # type: ignore[misc]
            """INSERT INTO job_postings (user_id, source, title, text, status)
               VALUES (%s, 'Greenhouse', 'Invented Engineer', 'An invented posting', 'received')
               RETURNING id""",
            (SEEDED_USER_ID,),
        ).fetchone()
        conn.execute(
            """INSERT INTO matches (job_posting_id, user_id, band, nice_met, reasons, gaps,
                                    profile_prompts, requirements, rubric_version)
               VALUES (%s, %s, 'Medium', 0, '[]', '[]', '[]', %s, 3)""",
            (
                posting_id,
                SEEDED_USER_ID,
                Jsonb([{"requirement": text, "result": result} for text, result in requirements]),
            ),
        )
        if applied:
            conn.execute(
                """INSERT INTO applications (user_id, job_posting_id, source, band, requirements,
                                             rubric_version)
                   VALUES (%s, %s, 'Greenhouse', 'Medium', '[]', 3)""",
                (SEEDED_USER_ID, posting_id),
            )
    return str(posting_id)


def changed() -> set[str]:
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute("SELECT job_posting_id FROM matches WHERE profile_changed").fetchall()
    return {str(row[0]) for row in rows}


def test_newly_confirmed_evidence_marks_unapplied_matches_it_may_change(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    rag = match([("Experience with RAG systems", "missing")])
    unknown = match([("RAG evaluation", "unknown")])
    generic = match([("Software development experience", "missing")])
    met = match([("RAG pipelines", "met")])
    applied = match([("RAG pipelines", "missing")], applied=True)
    unrelated = match([("Kubernetes in production", "missing")])

    [item] = github_items(client.post("/api/github", json={"username": "invented-person"}).json())
    assert changed() == set()  # Unconfirmed Evidence doesn't count yet.

    client.patch(f"/api/evidence/{item['id']}", json={"confirmed": True})

    assert changed() == {rag}
    assert not {met, applied, unrelated, unknown, generic} & changed()


def test_self_reported_and_confirm_all_mark_matches_too(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    kubernetes = match([("Kubernetes in production", "partial")])
    rag = match([("RAG systems", "missing")])

    client.post("/api/evidence", json={"text": "Ran Kubernetes clusters for three teams"})
    assert changed() == {kubernetes}

    client.post("/api/github", json={"username": "invented-person"})
    client.post("/api/evidence/confirm-all")
    assert changed() == {kubernetes, rag}


def test_only_githubs_public_api_is_called_with_no_login(monkeypatch: pytest.MonkeyPatch) -> None:
    # The request itself is checked: it's the only proof that no login is sent, so only public
    # repositories can be read.
    calls: list[tuple[str, dict[str, Any]]] = []

    def get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append((url, kwargs))
        status = {"invented-person": 200, "nobody-here": 404, "renamed": 301}.get(
            url.split("/")[4], 403
        )
        return httpx.Response(status, json=[repo("rag-search")] if status == 200 else {})

    monkeypatch.setattr(httpx, "get", get)

    assert [r["name"] for r in github.fetch_repos("invented-person")] == ["rag-search"]
    with pytest.raises(github.NoSuchUser):
        github.fetch_repos("nobody-here")
    with pytest.raises(github.Moved):
        github.fetch_repos("renamed")
    with pytest.raises(github.Unavailable):
        github.fetch_repos("rate-limited")
    url, kwargs = calls[0]
    assert url == "https://api.github.com/users/invented-person/repos"
    assert "Authorization" not in kwargs["headers"] and kwargs["follow_redirects"] is False


def test_one_letter_languages_count_and_repository_text_is_cleaned(
    client: TestClient, repos: list[dict[str, Any]]
) -> None:
    r_match = match([("Statistics in R", "partial")])
    repos[:] = [repo("stats", description="Models\nin R\u200b", language="R", topics=[])]

    [item] = github_items(client.post("/api/github", json={"username": "invented-person"}).json())
    client.patch(f"/api/evidence/{item['id']}", json={"confirmed": True})

    assert item["text"].startswith("GitHub project stats: Models in R. Language: R.")
    assert changed() == {r_match}


def test_a_renamed_account_says_to_use_the_new_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def moved(username: str) -> list[dict[str, Any]]:
        raise github.Moved

    monkeypatch.setattr(github, "fetch_repos", moved)
    response = client.post("/api/github", json={"username": "old-name"})
    assert response.status_code == 422 and "new username" in response.json()["detail"]
