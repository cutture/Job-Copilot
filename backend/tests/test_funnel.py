"""The Funnel, the Band table and Check-ins, counted from the person's own records."""

from typing import Any

import psycopg
from fastapi.testclient import TestClient

from job_copilot.db import SEEDED_USER_ID
from tests.conftest import OTHER, TEST_DB


def match(
    source: str = "Greenhouse",
    band: str = "High",
    *,
    apply_clicked: bool = False,
    submitted_days_ago: int | None = None,
    outcome: str | None = None,
    title: str = "Applied AI Engineer",
    user: Any = SEEDED_USER_ID,
) -> str:
    """A rated Match, and its Application as far as it got."""
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        [posting_id] = conn.execute(  # type: ignore[misc]
            """INSERT INTO job_postings (user_id, source, title, text, status, employer)
               VALUES (%s, %s, %s, 'An invented posting', 'received', 'Example Labs')
               RETURNING id""",
            (user, source, title),
        ).fetchone()
        conn.execute(
            """INSERT INTO matches (job_posting_id, user_id, band, nice_met, reasons, gaps,
                                    profile_prompts, requirements, rubric_version)
               VALUES (%s, %s, %s, 0, '[]', '[]', '[]', '[]', 3)""",
            (posting_id, user, band),
        )
        if apply_clicked or submitted_days_ago is not None:
            conn.execute(
                """INSERT INTO applications (user_id, job_posting_id, source, band, requirements,
                                             rubric_version, submitted_at, outcome)
                   VALUES (%s, %s, %s, %s, '[]', 3,
                           CASE WHEN %s::int IS NULL THEN NULL
                                ELSE now() - %s * interval '1 day' END, %s)""",
                (user, posting_id, source, band, submitted_days_ago, submitted_days_ago, outcome),
            )
    return str(posting_id)


def by_source(funnel: Any) -> dict[str, Any]:
    return {row["source"]: row for row in funnel["sources"]}


def test_the_funnel_counts_each_stage_from_records_split_by_source(client: TestClient) -> None:
    match("Greenhouse")
    match("Greenhouse", apply_clicked=True)
    match("Greenhouse", submitted_days_ago=3)
    match("Greenhouse", submitted_days_ago=20, outcome="interview")
    match("Greenhouse", submitted_days_ago=30, outcome="offer")
    match("Manual Source", submitted_days_ago=40, outcome="rejected")
    match("Manual Source")

    funnel = client.get("/api/funnel").json()

    greenhouse = by_source(funnel)["Greenhouse"]
    assert {
        k: greenhouse[k] for k in ("matches", "apply_clicks", "submitted", "interviews", "offers")
    } == {
        "matches": 5,
        "apply_clicks": 4,
        "submitted": 3,
        "interviews": 2,
        "offers": 1,
    }
    # One Submitted is still waiting, so it's left out of the result rather than counted a miss.
    assert (greenhouse["reported"], greenhouse["waiting"]) == (2, 1)
    total = funnel["total"]
    assert (total["matches"], total["submitted"], total["reported"]) == (7, 4, 3)


def test_the_band_table_counts_interviews_against_reported_outcomes_and_waits_for_30(
    client: TestClient,
) -> None:
    for n in range(30):
        match(band="High", submitted_days_ago=20, outcome="interview" if n < 9 else "no_response")
    match(band="Medium", submitted_days_ago=20, outcome="interview")
    match(band="Medium", submitted_days_ago=2)

    bands = {row["band"]: row for row in client.get("/api/funnel").json()["bands"]}

    assert {k: bands["High"][k] for k in ("reported", "interviews", "waiting", "judged")} == {
        "reported": 30,
        "interviews": 9,
        "waiting": 0,
        "judged": True,
    }
    assert {k: bands["Medium"][k] for k in ("reported", "interviews", "waiting", "judged")} == {
        "reported": 1,
        "interviews": 1,
        "waiting": 1,
        "judged": False,
    }
    assert bands["Low"]["reported"] == 0


def test_a_check_in_lists_submitted_applications_with_no_outcome_after_14_days(
    client: TestClient,
) -> None:
    match(submitted_days_ago=15, title="Old Engineer")
    match(submitted_days_ago=13, title="Recent Engineer")
    match(submitted_days_ago=30, outcome="no_response", title="Answered Engineer")

    check_ins = client.get("/api/check-ins").json()

    assert [(c["title"], c["employer"]) for c in check_ins] == [("Old Engineer", "Example Labs")]
    application_id = check_ins[0]["application_id"]
    client.put(f"/api/applications/{application_id}/outcome", json={"outcome": "no_response"})
    assert client.get("/api/check-ins").json() == []


def test_the_funnel_and_check_ins_are_only_the_persons_own(client: TestClient) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("INSERT INTO users (id) VALUES (%s) ON CONFLICT DO NOTHING", (OTHER,))
    match(submitted_days_ago=20, user=OTHER)

    assert client.get("/api/funnel").json()["total"]["matches"] == 0
    assert client.get("/api/check-ins").json() == []


def test_apply_clicks_count_under_the_same_source_as_their_match(client: TestClient) -> None:
    match("Greenhouse", apply_clicked=True)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE applications SET source = 'Manual Source'")

    sources = by_source(client.get("/api/funnel").json())

    assert list(sources) == ["Greenhouse"]
    assert (sources["Greenhouse"]["matches"], sources["Greenhouse"]["apply_clicks"]) == (1, 1)
