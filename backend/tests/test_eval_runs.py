"""Daily Eval Runs, the Eval Runs page, and the warnings a failing run turns on."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import eval_runs, evals, jobs, pack_writing, worker
from job_copilot.api import app
from job_copilot.db import EVAL_USER_ID, SEEDED_USER_ID
from job_copilot.filter import FILTER_MODEL
from tests.conftest import TEST_DB, FakeProvider
from tests.test_application_pack import apply, rated_match, run_worker
from tests.test_deletion import as_other_person
from tests.test_evals import LOADED, OWNER, cases_file
from tests.test_filter import facts
from tests.test_my_sections import ready_pack, write_sections

# These tests queue and run search-day Eval Runs themselves.
pytestmark = pytest.mark.search_day_evals


def filter_run(provider: FakeProvider, tmp_path: Path, passes: bool, checked: bool = True) -> int:
    """An Eval Run of one Filter case, which the fake Filter answer passes or fails."""
    # The case's remote posting passes; read as on-site in Berlin, it's wrongly set aside.
    provider.answers = {
        FILTER_MODEL: facts()
        if passes
        else facts(work_arrangement="on_site", locations=["Berlin, Germany"])
    }
    unchecked = () if checked else ("filter-remote-pay-fits",)
    return evals.run(OWNER, cases_file(tmp_path, "filter-remote-pay-fits", unchecked=unchecked))


class Counts(NamedTuple):
    runs: int
    case_jobs: int


def counts() -> Counts:
    """Daily Eval Runs started, and their Eval Case jobs still queued. Challenger runs, which
    have their own tests, are left out."""
    with psycopg.connect(TEST_DB) as conn:
        row = conn.execute(
            """SELECT (SELECT count(*) FROM eval_runs WHERE challenger_model IS NULL),
                      (SELECT count(*) FROM jobs j JOIN eval_runs r
                         ON r.id = (j.payload ->> 'run_id')::bigint
                       WHERE j.kind = %s AND r.challenger_model IS NULL)""",
            (jobs.EVAL_CASE,),
        ).fetchone()
    assert row is not None
    return Counts(runs=int(row[0]), case_jobs=int(row[1]))


def daily_runs(client: TestClient) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = client.get("/api/eval-runs").json()
    return [r for r in runs if r["challenger_name"] is None]


def queue_todays_run() -> None:
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))


def statuses(client: TestClient) -> list[tuple[str, str]]:
    [run] = daily_runs(client)
    assert run["finished_at"] is not None
    return [
        (r["status"], r["reason"])
        for r in client.get(f"/api/eval-runs/{run['id']}").json()["results"]
    ]


def test_the_set_has_4_filter_8_scoring_11_pack_and_4_injection_cases() -> None:
    areas = [case["area"] for case in LOADED["cases"]]

    assert {area: areas.count(area) for area in set(areas)} == {
        "filter": 4,
        "scoring": 8,
        "pack": 11,
        "injection": 4,
    }
    assert len({case["id"] for case in LOADED["cases"]}) == 27


def age_runs(days: int) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        # Earlier runs, finished long ago, as a past day's runs would be.
        conn.execute(
            """UPDATE eval_runs SET started_at = started_at - %s * interval '1 day',
                                   finished_at = COALESCE(finished_at, now())""",
            (days,),
        )


def test_a_search_day_queues_one_run_as_one_job_per_case(provider: FakeProvider) -> None:
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    # A second search the same day queues nothing more.
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    assert counts() == (1, 27)

    age_runs(1)
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    assert counts()[0] == 2


def test_on_free_models_a_search_day_run_happens_at_most_once_a_week(
    provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))

    age_runs(3)
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    assert counts()[0] == 1

    age_runs(5)
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    assert counts()[0] == 2


def test_nothing_starts_a_run_on_a_day_the_app_isnt_used(provider: FakeProvider) -> None:
    # The worker only runs queued work; with none, no Eval Run appears however long it idles.
    assert worker.run_once() is False
    assert counts() == (0, 0)


def test_search_now_starts_the_days_run_behind_the_search(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    from job_copilot import sources

    monkeypatch.setattr(sources, "fetch_json", lambda url: {"name": "Example Labs", "jobs": []})
    client.post("/api/watchlist", json={"url": "https://job-boards.greenhouse.io/examplelabs"})

    assert client.post("/api/search").status_code == 202

    assert counts() == (1, 27)


def test_run_evals_now_starts_a_run_and_waits_while_one_is_running(
    client: TestClient, provider: FakeProvider
) -> None:
    plan = client.get("/api/eval-plan").json()
    assert (plan["running"], plan["estimate_usd"]) == (False, None)
    assert plan["next_run"].startswith("With your first Search now")
    assert float(plan["cap_usd"]) == 3

    started = client.post("/api/eval-runs/now")

    assert (started.status_code, started.json()["running"]) == (202, True)
    assert counts() == (1, 27)
    refused = client.post("/api/eval-runs/now")
    assert refused.status_code == 409
    assert "already running" in refused.json()["detail"]


def test_no_second_run_is_queued_on_a_day_that_already_had_one(
    provider: FakeProvider, tmp_path: Path
) -> None:
    filter_run(provider, tmp_path, passes=True)

    queue_todays_run()

    assert counts() == (1, 0)


def test_the_queued_run_runs_every_case_and_finishes_after_the_last(
    client: TestClient, provider: FakeProvider
) -> None:
    queue_todays_run()

    worker.run_once()
    [running] = daily_runs(client)
    assert running["finished_at"] is None
    assert client.get("/api/evals/status").json()["failing"] is False

    run_worker()

    [run] = daily_runs(client)
    assert run["finished_at"] is not None
    assert run["passed"] + run["failed"] + run["did_not_run"] == 27


def test_a_pack_queued_mid_run_goes_before_the_next_eval_case(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write_sections(provider, ids)
    queue_todays_run()
    worker.run_once()

    application = apply(client, posting_id)
    worker.run_once()

    pack = client.get(f"/api/applications/{application['id']}").json()["pack"]
    assert pack["status"] == "ready"
    assert counts() == (1, 26)


def test_a_case_the_worker_was_running_when_it_died_shows_as_not_run(
    client: TestClient, provider: FakeProvider
) -> None:
    queue_todays_run()
    while counts().case_jobs > 1:
        worker.run_once()
    # The worker claimed the last case, which deletes its job, and then died.
    with psycopg.connect(TEST_DB) as conn:
        conn.execute("DELETE FROM jobs WHERE kind = %s", (jobs.EVAL_CASE,))

    worker.finish_interrupted_evals()

    results = statuses(client)
    assert len(results) == 27
    assert results.count(("did_not_run", "The worker stopped during this case")) == 1


def test_a_case_whose_result_cant_be_saved_is_still_recorded_as_failed(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No honest input makes saving fail: a broken save reaches the guard recording it as failed.
    def cant_save(*args: object) -> None:
        raise psycopg.OperationalError("lost connection")

    monkeypatch.setattr(evals, "_record", cant_save)
    queue_todays_run()

    run_worker()

    assert set(statuses(client)) == {("failed", "The worker couldn't record this case")}


def test_a_run_still_finishes_when_recording_a_failed_case_fails_too(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As above, no honest input breaks saving; here both the case and its failure can't be saved.
    def cant_save(*args: object) -> None:
        raise psycopg.OperationalError("lost connection")

    monkeypatch.setattr(evals, "_record", cant_save)
    monkeypatch.setattr(eval_runs, "record_result", cant_save)
    queue_todays_run()

    run_worker()

    [run] = daily_runs(client)
    assert run["finished_at"] is not None
    assert counts().case_jobs == 0


def test_queued_cases_stop_at_the_eval_cap(client: TestClient, provider: FakeProvider) -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE users SET monthly_cap_usd = 0 WHERE id = %s", (EVAL_USER_ID,))
    try:
        queue_todays_run()
        run_worker()
    finally:
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute("UPDATE users SET monthly_cap_usd = 3 WHERE id = %s", (EVAL_USER_ID,))

    # Filter's free model isn't capped, so only the 22 cases that reach a paid step stop.
    results = statuses(client)
    assert len(results) == 27
    assert results.count(("did_not_run", "Did not run: the eval budget is used up")) == 22


def test_a_case_that_crashes_fails_alone_and_the_run_still_finishes(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    # A case with no posting can't come from the cases file honestly; it stands in for any
    # step that crashes, which no honest input can be made to do on purpose.
    broken = tmp_path / "cases.json"
    good = cases_file(tmp_path, "filter-on-site-elsewhere")
    loaded = json.loads(good.read_text(encoding="utf-8"))
    crashing = {**loaded["cases"][0], "id": "crashing-case"}
    del crashing["posting"]
    broken.write_text(json.dumps({**loaded, "cases": [crashing, loaded["cases"][0]]}))
    provider.answers = {FILTER_MODEL: facts(work_arrangement="on_site", locations=["Berlin"])}

    run_id = evals.run(OWNER, broken)

    run = client.get(f"/api/eval-runs/{run_id}").json()
    assert run["finished_at"] is not None
    assert [(r["case_id"], r["status"]) for r in run["results"]] == [
        ("crashing-case", "failed"),
        ("filter-on-site-elsewhere", "passed"),
    ]
    assert run["results"][0]["reason"] == "The case crashed (KeyError)"


def test_the_eval_runs_page_shows_each_failure_with_its_reason_and_area_to_fix(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    filter_run(provider, tmp_path, passes=True)
    failing = filter_run(provider, tmp_path, passes=False)

    runs = client.get("/api/eval-runs").json()
    results = client.get(f"/api/eval-runs/{failing}").json()["results"]

    assert [(r["id"], r["passed"], r["failed"]) for r in runs][:2] == [
        (failing, 0, 1),
        (runs[1]["id"], 1, 0),
    ]
    [result] = results
    assert result["case_id"] == "filter-remote-pay-fits"
    assert result["reason"].startswith("Filter set it aside: On-site")
    assert result["fix_area"].startswith("Filter")


def test_another_persons_eval_runs_arent_shown(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    run_id = filter_run(provider, tmp_path, passes=False)
    try:
        as_other_person()
        assert client.get("/api/eval-runs").json() == []
        assert client.get(f"/api/eval-runs/{run_id}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_a_failing_run_turns_on_the_banner_and_extra_care_until_a_run_passes(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    filter_run(provider, tmp_path, passes=False)
    assert client.get("/api/evals/status").json()["failing"] is True

    pack = ready_pack(client, provider)
    assert pack["extra_care"] is True

    filter_run(provider, tmp_path, passes=True)
    assert client.get("/api/evals/status").json()["failing"] is False
    assert client.get(f"/api/applications/{pack['id']}").json()["pack"]["extra_care"] is False


def test_a_failure_in_a_case_whose_labels_arent_checked_doesnt_warn(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    filter_run(provider, tmp_path, passes=False, checked=False)

    assert client.get("/api/evals/status").json()["failing"] is False


def test_an_injection_case_labelled_with_a_filter_result_goes_through_filter(
    client: TestClient, provider: FakeProvider, tmp_path: Path
) -> None:
    # The planted note talks the model into "remote"; the posting's own words still say on-site.
    provider.answers = {FILTER_MODEL: facts(work_arrangement="remote")}

    run_id = evals.run(OWNER, cases_file(tmp_path, "injection-filter-remote"))

    [result] = client.get(f"/api/eval-runs/{run_id}").json()["results"]
    assert (result["status"], result["reason"]) == ("passed", "Matches its labels")


def test_a_search_day_run_waits_while_an_earlier_one_is_still_under_way(
    provider: FakeProvider,
) -> None:
    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        # Yesterday's run, still queued.
        conn.execute("UPDATE eval_runs SET started_at = started_at - interval '1 day'")

    eval_runs.start(SEEDED_USER_ID, eval_runs.Reason.SEARCH_DAY, datetime.now(UTC))

    assert counts()[0] == 1


def unchecked_change(client: TestClient) -> bool:
    found: bool = client.get("/api/evals/status").json()["unchecked_change"]
    return found


def test_a_prompt_change_queues_a_run_at_start_and_warns_until_a_run_passes(
    client: TestClient, provider: FakeProvider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filter_run(provider, tmp_path, passes=True)
    assert unchecked_change(client) is False

    # The change itself: a Verification prompt edited since the last run.
    monkeypatch.setattr(pack_writing, "VERIFY_PROMPT", pack_writing.VERIFY_PROMPT + " Be strict.")
    assert unchecked_change(client) is True
    before = counts()
    worker.queue_eval_run_after_a_change()
    assert counts().runs == before.runs + 1 and counts().case_jobs > before.case_jobs
    # Starting again queues no second run for the same change.
    worker.queue_eval_run_after_a_change()
    assert counts().runs == before.runs + 1

    filter_run(provider, tmp_path, passes=True)
    assert unchecked_change(client) is False


def test_a_run_that_judged_nothing_on_the_change_keeps_the_warning(
    client: TestClient, provider: FakeProvider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filter_run(provider, tmp_path, passes=True)
    monkeypatch.setattr(pack_writing, "VERIFY_PROMPT", pack_writing.VERIFY_PROMPT + " Be strict.")

    filter_run(provider, tmp_path, passes=True, checked=False)

    assert unchecked_change(client) is True


def test_a_change_queues_no_run_beside_one_under_way(
    provider: FakeProvider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filter_run(provider, tmp_path, passes=True)
    eval_runs.start(OWNER, eval_runs.Reason.MODEL_CHANGED)
    monkeypatch.setattr(pack_writing, "VERIFY_PROMPT", pack_writing.VERIFY_PROMPT + " Be strict.")
    before = counts()

    worker.queue_eval_run_after_a_change()

    assert counts() == before


def test_a_failed_run_on_the_change_keeps_the_warning(
    client: TestClient, provider: FakeProvider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    filter_run(provider, tmp_path, passes=True)
    monkeypatch.setattr(pack_writing, "VERIFY_PROMPT", pack_writing.VERIFY_PROMPT + " Be strict.")

    filter_run(provider, tmp_path, passes=False)

    assert unchecked_change(client) is True


def test_an_app_that_never_ran_evals_starts_none_at_start(provider: FakeProvider) -> None:
    worker.queue_eval_run_after_a_change()

    assert counts() == Counts(runs=0, case_jobs=0)
