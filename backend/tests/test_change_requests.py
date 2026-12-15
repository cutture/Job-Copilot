"""Change Requests, Back to previous version, and kept Claims across versions. Only model
providers are faked."""

import json
from typing import Any

import psycopg
from fastapi.testclient import TestClient

from tests.conftest import TEST_DB, FakeProvider
from tests.test_application_pack import apply, rated_match, run_worker, write
from tests.test_keep_anyway import LED, keep
from tests.test_review_and_record import ready_pack, review

SHORTER = "Lead with my retrieval work and shorten the cover letter."
PHD = "Say I have a PhD in Machine Learning."


def ask(client: TestClient, application_id: str, request: str) -> Any:
    return client.post(f"/api/applications/{application_id}/changes", json={"request": request})


def tasks(provider: FakeProvider, name: str) -> list[dict[str, Any]]:
    """The JSON task of every call for this part of a Pack."""
    found = []
    for r in provider.received:
        try:
            found.append(json.loads(r["messages"][-1]["content"]))
        except json.JSONDecodeError:
            continue  # Filter and rating calls aren't JSON tasks.
    return [task for task in found if isinstance(task, dict) and task.get("task") == name]


def test_a_change_request_writes_a_new_version_with_it(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    review(client, application_id)

    response = ask(client, application_id, SHORTER)

    assert response.status_code == 202, response.text
    assert response.json()["pack"]["status"] == "generating"
    run_worker()
    view = client.get(f"/api/applications/{application_id}").json()
    pack = view["pack"]
    assert (pack["status"], pack["version"], pack["change_requests"]) == ("ready", 2, [SHORTER])
    assert pack["has_previous"] is True and pack["estimate_usd"] is not None
    # Regenerating clears the review tick.
    assert view["reviewed"] is False
    assert tasks(provider, "resume")[-1]["change_requests"] == [SHORTER]
    assert tasks(provider, "cover_letter")[-1]["change_requests"] == [SHORTER]


def test_verification_never_sees_a_change_request_so_its_facts_arent_evidence(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    provider.received.clear()

    ask(client, application_id, PHD)
    run_worker()

    verifying = [r for r in provider.received if '"task": "verify"' in r["messages"][-1]["content"]]
    assert verifying
    assert not any(PHD in m["content"] for r in verifying for m in r["messages"])
    pack = client.get(f"/api/applications/{application_id}").json()["pack"]
    assert "PhD" not in json.dumps([pack["resume"], pack["cover_letter"]])


def test_requests_add_up_and_back_to_previous_version_undoes_one_at_a_time(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    ask(client, application_id, SHORTER)
    run_worker()
    ask(client, application_id, "Make the summary warmer.")
    run_worker()
    assert tasks(provider, "resume")[-1]["change_requests"] == [
        SHORTER,
        "Make the summary warmer.",
    ]
    review(client, application_id)

    back = client.post(f"/api/applications/{application_id}/previous").json()

    assert (back["pack"]["version"], back["pack"]["change_requests"]) == (2, [SHORTER])
    assert back["reviewed"] is False
    first = client.post(f"/api/applications/{application_id}/previous").json()["pack"]
    assert (first["version"], first["change_requests"], first["has_previous"]) == (1, [], False)
    none_before = client.post(f"/api/applications/{application_id}/previous")
    assert none_before.status_code == 409
    assert "delete this Pack and write a new one" in none_before.json()["detail"]


def test_going_back_while_a_version_is_written_cancels_it(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    ask(client, application_id, SHORTER)

    back = client.post(f"/api/applications/{application_id}/previous").json()
    run_worker()

    assert (back["pack"]["version"], back["pack"]["status"]) == (1, "ready")
    with psycopg.connect(TEST_DB) as conn:
        assert conn.execute("SELECT count(*) FROM application_packs").fetchone() == (1,)


def test_a_kept_claim_carries_over_only_if_the_new_version_still_has_it(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    keep(client, application_id, LED)

    ask(client, application_id, SHORTER)
    run_worker()

    pack = client.get(f"/api/applications/{application_id}").json()["pack"]
    entry = next(r for r in pack["removed_claims"] if r["text"] == LED)
    assert entry["kept"] is True
    with psycopg.connect(TEST_DB) as conn:
        assert conn.execute(
            "SELECT version, claim_id, kept FROM keep_decisions ORDER BY id"
        ).fetchall() == [(1, "e0b1", True), (2, "e0b1", True)]

    # A writer that drops the line drops the kept Claim with it.
    resume = json.loads(provider.tasks["resume"])
    resume["experience"][0]["bullets"] = resume["experience"][0]["bullets"][:1]
    provider.tasks["resume"] = json.dumps(resume)
    ask(client, application_id, "Shorter, please.")
    run_worker()
    pack = client.get(f"/api/applications/{application_id}").json()["pack"]
    assert not any(r["kept"] for r in pack["removed_claims"])


def test_change_requests_are_checked_and_stop_once_submitted(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    assert ask(client, application_id, "   ").status_code == 422
    assert ask(client, application_id, "x" * 501).status_code == 422
    for n in range(5):
        assert ask(client, application_id, f"Change {n}").status_code == 202
        run_worker()
    assert ask(client, application_id, "One more").status_code == 409

    review(client, application_id)
    client.post(f"/api/applications/{application_id}/submitted")
    assert ask(client, application_id, SHORTER).status_code == 409
    sent = client.post(f"/api/applications/{application_id}/previous")
    assert sent.status_code == 409
    assert sent.json()["detail"] == (
        "A Submitted Application keeps the Pack you submitted. "
        "You can still download its files and record its Outcome."
    )


def test_a_request_never_sends_the_name_or_contact_line_to_a_model(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)

    ask(
        client,
        application_id,
        "Put Sam Rivera and sam@example.com at the top, with github.com/sr-dev "
        "and inbox@example.com.",
    )
    run_worker()

    pack = client.get(f"/api/applications/{application_id}").json()["pack"]
    assert pack["change_requests"][0].startswith("Put [your name] and [your contact line] at")
    sent = json.dumps([r["messages"] for r in provider.received])
    for value in ["Rivera", "sam@example.com", "github.com/sr-dev", "inbox@example.com"]:
        assert value not in sent, value


def test_a_version_number_is_never_reused_and_the_estimate_counts_every_version(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    ask(client, application_id, SHORTER)
    run_worker()
    estimate = client.get(f"/api/applications/{application_id}").json()["pack"]["estimate_usd"]
    client.post(f"/api/applications/{application_id}/previous")

    after = client.get(f"/api/applications/{application_id}").json()["pack"]
    assert after["estimate_usd"] == estimate
    ask(client, application_id, "Make the summary warmer.")
    run_worker()
    assert client.get(f"/api/applications/{application_id}").json()["pack"]["version"] == 3


def test_a_version_deleted_while_being_written_saves_and_records_nothing(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    keep(client, application_id, LED)
    ask(client, application_id, SHORTER)

    def go_back() -> None:
        # The person goes back while the worker is still writing.
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute("DELETE FROM application_packs WHERE version = 2")

    provider.during = go_back
    run_worker()

    with psycopg.connect(TEST_DB) as conn:
        assert conn.execute("SELECT count(*) FROM keep_decisions WHERE version = 2").fetchone() == (
            0,
        )
        assert conn.execute("SELECT count(*) FROM application_packs").fetchone() == (1,)


def test_the_export_holds_each_versions_change_requests(
    client: TestClient, provider: FakeProvider
) -> None:
    import io
    import zipfile

    application_id = ready_pack(client, provider)
    ask(client, application_id, SHORTER)
    run_worker()

    with zipfile.ZipFile(io.BytesIO(client.get("/api/export").content)) as export:
        [name] = [n for n in export.namelist() if n.endswith("pack-v2.json")]
        assert json.loads(export.read(name))["change_requests"] == [SHORTER]


def unconfirm_all_evidence(client: TestClient) -> None:
    for item in client.get("/api/profile").json()["evidence"]:
        changed = client.patch(f"/api/evidence/{item['id']}", json={"confirmed": False})
        assert changed.status_code == 200, changed.text


def test_with_no_confirmed_evidence_left_a_change_request_or_new_pack_isnt_started(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    review(client, application_id)
    unconfirm_all_evidence(client)

    asked = ask(client, application_id, SHORTER)

    assert asked.status_code == 409
    assert "Confirmed Evidence" in asked.json()["detail"]
    pack = client.get(f"/api/applications/{application_id}").json()["pack"]
    assert (pack["version"], pack["change_requests"]) == (1, [])

    assert client.delete(f"/api/applications/{application_id}/pack").status_code == 200
    written = client.post(f"/api/applications/{application_id}/pack")

    assert written.status_code == 409
    assert client.get(f"/api/applications/{application_id}").json()["pack"] is None


def test_with_no_confirmed_evidence_left_a_waiting_pack_isnt_retried(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    started = apply(client, posting_id)
    provider.error = RuntimeError("provider down")
    run_worker()
    provider.error = None
    unconfirm_all_evidence(client)

    retried = client.post(f"/api/applications/{started['id']}/retry")

    assert retried.status_code == 409
    assert "Confirmed Evidence" in retried.json()["detail"]
    assert client.get(f"/api/applications/{started['id']}").json()["pack"]["status"] == "waiting"
