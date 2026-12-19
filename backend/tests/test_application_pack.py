"""Apply and Application Pack journeys. Only model providers are faked."""

import json
import threading
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import gateway, rating
from job_copilot.api import app, current_user_id
from tests.conftest import TEST_DB, FakeProvider, run_worker, task_of
from tests.test_rating import (
    POSTING,
    add_evidence,
    answer,
    rate_posting,
    requirement,
    set_profile,
    three_met,
)

PYTHON = "Python Developer, Example Co, Jan 2021 to present"
RETRIEVAL = "Shipped Python retrieval systems to production"
TEAM = "Member of a team of six engineers"
EDUCATION = "BSc Computer Science, Example University"
TOO_LONG = "Built " + "very " * 130 + "large systems"


def claim(text: str, *evidence: int) -> dict[str, Any]:
    return {"text": text, "evidence": list(evidence)}


def judgement(claim_id: str, name: str, *evidence: Any) -> dict[str, Any]:
    return {"id": claim_id, "verdict": name, "evidence": list(evidence)}


def rated_match(client: TestClient, provider: FakeProvider) -> tuple[str, dict[str, int]]:
    set_profile(client, education=EDUCATION)
    ids = {
        "python": add_evidence(client, PYTHON),
        "retrieval": add_evidence(client, RETRIEVAL),
        "team": add_evidence(client, TEAM),
    }
    nice = requirement("Terraform", "Terraform is a plus", kind="nice_to_have", result="missing")
    posting = rate_posting(client, provider, answer(*three_met(ids["retrieval"]), nice))
    assert posting["match"]["band"] == "High"
    return posting["id"], ids


def write(provider: FakeProvider, ids: dict[str, int], **answers: str) -> None:
    """The writer's drafts, with planted traps, and Verification's judgements on them."""
    py, rag, team = ids["python"], ids["retrieval"], ids["team"]
    resume = {
        "skills": [
            claim("Python", py),
            claim("Kubernetes"),
            claim("FastAPI", py),
            # A naive check takes 3.0 for Evidence 3; only whole numbers count.
            {"text": "Rust", "evidence": [True, float(py)]},
            claim(TOO_LONG, rag),
        ],
        "experience": [
            {
                "heading": claim(PYTHON, py),
                "bullets": [
                    claim("Shipped retrieval systems to production", rag),
                    claim("Led a team of six engineers", team),
                    claim("Cut support costs by 40%", rag),
                ],
            },
            {
                "heading": claim("Staff Engineer, Example Corp, 2010 to 2012"),
                "bullets": [claim("Worked in a team of six engineers", team)],
            },
        ],
        "education": [claim(EDUCATION, 0)],
    }
    letter = {
        "paragraphs": [
            {"sentences": [claim("Dear Northwind Labs hiring team,")]},
            {
                "sentences": [
                    claim("I have 5 years of Python.", py),
                    claim("I shipped retrieval systems.", rag),
                ]
            },
            {"sentences": [claim("I bring 10 years of leadership."), claim("Thank you.")]},
            {"sentences": [claim("A fourth paragraph the letter has no room for.")]},
        ]
    }
    checked = [
        judgement("s0", "reworded", py),
        judgement("s1", "not_a_claim"),
        # s2 gets no judgement.
        judgement("s3", "reworded", True, float(py)),
        judgement("e0", "reworded", py),
        judgement("e0b0", "reworded", rag),
        judgement("e0b1", "stretched", team),
        judgement("e1", "invented"),
        judgement("e1b0", "reworded", team),
        judgement("d0", "reworded", 0),
        judgement("c0s0", "not_a_claim"),
        judgement("c1s0", "reworded", py),
        judgement("c1s1", "reworded", rag),
        judgement("c2s0", "not_a_claim"),
        judgement("c2s1", "not_a_claim"),
    ]
    provider.tasks = {
        "resume": json.dumps(resume),
        "cover_letter": answers.get("cover_letter", json.dumps(letter)),
        "verify": answers.get("verify", json.dumps({"statements": checked})),
    }


def apply(client: TestClient, posting_id: str) -> dict[str, Any]:
    response = client.post("/api/applications", json={"job_posting_id": posting_id})
    assert response.status_code in (200, 201), response.text
    application: dict[str, Any] = response.json()
    return application


def texts(claims: list[dict[str, Any]]) -> list[str]:
    return [c["text"] for c in claims]


def by_kind(resume: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A served resume's sections by kind."""
    return {section["kind"]: section for section in resume["sections"]}


def test_apply_starts_an_application_and_a_verified_pack(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)

    started = apply(client, posting_id)

    assert (started["band"], started["source"], started["rubric_version"]) == (
        "High",
        "Manual Source",
        rating.RUBRIC_VERSION,
    )
    assert started["pack"]["status"] == "generating"
    assert started["pack"]["resume"] is None
    with psycopg.connect(TEST_DB) as conn:
        saved = conn.execute("SELECT requirements FROM applications").fetchone()
    assert saved is not None and [r["requirement"] for r in saved[0]][:3] == [
        "Skill 0",
        "Skill 1",
        "Skill 2",
    ]

    run_worker()
    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]

    assert (pack["status"], pack["version"], pack["model"]) == (
        "ready",
        1,
        "Claude Haiku 5.5",
    )
    resume = pack["resume"]
    assert [(s["kind"], s["heading"]) for s in resume["sections"]] == [
        ("skills", "Skills"),
        ("experience", "Experience"),
        ("education", "Education"),
    ]
    sections = by_kind(resume)
    assert texts(sections["skills"]["claims"]) == ["Python"]
    assert len(sections["experience"]["roles"]) == 1
    role = sections["experience"]["roles"][0]
    assert role["heading"]["text"] == PYTHON
    assert texts(role["lines"]) == ["Shipped retrieval systems to production"]
    assert texts(sections["education"]["claims"]) == [EDUCATION]
    assert sections["skills"]["claims"][0]["evidence"] == [
        {"text": PYTHON, "origin": "self_reported", "deleted": False, "id": ids["python"]}
    ]
    assert sections["education"]["claims"][0]["evidence"] == [
        {
            "text": f"Education: {EDUCATION}",
            "origin": "profile",
            "deleted": False,
            "id": None,
        }
    ]
    paragraphs = pack["cover_letter"]["paragraphs"]
    assert [texts(p) for p in paragraphs] == [
        ["Dear Northwind Labs hiring team,"],
        ["I have 5 years of Python.", "I shipped retrieval systems."],
        ["Thank you."],
    ]
    listed = {p["id"]: p for p in client.get("/api/job-postings").json()}
    assert listed[posting_id]["application_id"] == started["id"]


def test_verification_removes_stretched_and_invented_claims_and_lists_them(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    started = apply(client, posting_id)
    run_worker()

    removed = client.get(f"/api/applications/{started['id']}").json()["pack"]["removed_claims"]

    by_text = {r["text"]: r for r in removed}
    too_long = next(text for text in by_text if text.startswith("Built very"))
    # Listed in the order they'd have appeared: the resume's sections, then the cover letter.
    assert [r["text"] for r in removed] == [
        "Kubernetes",
        "FastAPI",
        "Rust",
        too_long,
        "Led a team of six engineers",
        "Cut support costs by 40%",
        "Staff Engineer, Example Corp, 2010 to 2012",
        "Worked in a team of six engineers",
        "I bring 10 years of leadership.",
    ]
    assert {text: r["kind"] for text, r in by_text.items()} == {
        # A resume line always states something about the person.
        "Kubernetes": "invented",
        "FastAPI": "unchecked",
        # Neither true nor 3.0 is an Evidence number, so nothing supports it.
        "Rust": "invented",
        too_long: "unchecked",
        "Led a team of six engineers": "stretched",
        # Caught by code before the model saw it.
        "Cut support costs by 40%": "stretched",
        "Staff Engineer, Example Corp, 2010 to 2012": "invented",
        "Worked in a team of six engineers": "with_heading",
        "I bring 10 years of leadership.": "invented",
    }
    # Too long to check, and shown shortened, never cut and kept.
    assert by_text[too_long]["reason"] == "It's too long to check."
    assert too_long.endswith("…") and len(too_long) == 601
    assert by_text["Led a team of six engineers"]["reason"] == (
        f"It goes beyond what your Evidence says: “{TEAM}”"
    )
    assert by_text["Cut support costs by 40%"]["reason"] == "Your Evidence doesn't show 40%."
    for item in removed:
        assert item["next_step"].startswith("If it's true, add Evidence")


def test_each_part_is_its_own_call_and_verification_sees_no_writing_context(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    before = len(provider.received)
    apply(client, posting_id)
    run_worker()

    calls = provider.received[before:]
    tasks = [json.loads(c["messages"][-1]["content"])["task"] for c in calls]
    # The resume and cover letter are written at the same time, so either may come first.
    assert sorted(tasks[:2]) == ["cover_letter", "resume"] and tasks[2] == "verify"
    by_task = {task: call for task, call in zip(tasks[:3], calls[:3], strict=True)}
    writers = [by_task["resume"], by_task["cover_letter"]]
    # Asked again, Verification is sent only the one line it left out, FastAPI.
    again = json.loads(calls[-1]["messages"][-1]["content"])["statements"]
    assert [s["text"] for s in again] == ["FastAPI"]
    assert {c["model"] for c in calls} == {"anthropic/claude-haiku-5-5"}
    # The cover letter is about the main Requirements only.
    asked = [json.loads(c["messages"][-1]["content"])["requirements"] for c in writers]
    assert "Terraform" in [r["requirement"] for r in asked[0]]
    assert {r["kind"] for r in asked[1]} <= {"hard_blocker", "must_have"}
    verification = by_task["verify"]
    sent = json.dumps(verification["messages"])
    assert POSTING[:40] not in sent
    for writer in writers:
        assert writer["messages"][0]["content"] not in sent


def test_a_failing_model_makes_the_pack_wait_with_a_warning_until_retried(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    started = apply(client, posting_id)
    provider.error = RuntimeError("provider down")
    run_worker()

    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert pack["status"] == "waiting"
    assert pack["warning"].startswith("We couldn't write this Application Pack.")
    assert pack["resume"] is None

    provider.error = None
    assert client.post(f"/api/applications/{started['id']}/retry").status_code == 202
    run_worker()

    assert client.get(f"/api/applications/{started['id']}").json()["pack"]["status"] == "ready"
    assert client.post(f"/api/applications/{started['id']}/retry").status_code == 409


def verify_asks(provider: FakeProvider) -> int:
    return sum(task_of(r["messages"]) == "verify" for r in provider.received)


def test_an_answer_that_isnt_json_is_asked_once_more_before_the_pack_waits(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids, verify="Everything looks true!")
    started = apply(client, posting_id)
    run_worker()

    assert verify_asks(provider) == 2
    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert pack["status"] == "waiting"


def test_a_good_second_answer_writes_the_pack(client: TestClient, provider: FakeProvider) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    good = provider.tasks["verify"]
    provider.tasks["verify"] = "Everything looks true!"

    def second_answer_is_good() -> None:
        if verify_asks(provider) == 2:
            provider.tasks["verify"] = good

    provider.during = second_answer_is_good
    started = apply(client, posting_id)
    run_worker()

    # Ready, though Verification's first answer couldn't be used.
    assert client.get(f"/api/applications/{started['id']}").json()["pack"]["status"] == "ready"


def test_a_pack_whose_verification_fails_is_never_saved_or_shown(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids, verify="Everything looks true!")
    started = apply(client, posting_id)
    run_worker()

    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert (pack["status"], pack["resume"], pack["cover_letter"]) == ("waiting", None, None)
    assert "their answer couldn't be used" in pack["warning"]
    with psycopg.connect(TEST_DB) as conn:
        stored = conn.execute("SELECT resume, cover_letter FROM application_packs").fetchone()
    assert stored == (None, None)


def test_a_cover_letter_in_the_wrong_shape_makes_the_pack_wait(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    # Sentences with no paragraphs around them.
    write(provider, ids, cover_letter=json.dumps({"paragraphs": [claim("Hello.")]}))
    started = apply(client, posting_id)
    run_worker()

    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert (pack["status"], pack["cover_letter"]) == ("waiting", None)


def test_apply_again_opens_the_same_application(client: TestClient, provider: FakeProvider) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    first = apply(client, posting_id)

    again = client.post("/api/applications", json={"job_posting_id": posting_id})

    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    with psycopg.connect(TEST_DB) as conn:
        packs = conn.execute("SELECT count(*) FROM application_packs").fetchone()
    assert packs == (1,)


def test_apply_needs_a_rated_match(client: TestClient) -> None:
    response = client.post("/api/applications", json={"job_posting_id": str(uuid4())})

    assert response.status_code == 409


def test_each_person_sees_only_their_own_applications(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    started = apply(client, posting_id)
    other = UUID("00000000-0000-0000-0000-000000000002")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("INSERT INTO users (id) VALUES (%s) ON CONFLICT DO NOTHING", (other,))
    app.dependency_overrides[current_user_id] = lambda: other
    try:
        assert client.get(f"/api/applications/{started['id']}").status_code == 404
        assert client.post(f"/api/applications/{started['id']}/retry").status_code == 404
        assert (
            client.post("/api/applications", json={"job_posting_id": posting_id}).status_code == 409
        )
    finally:
        app.dependency_overrides.clear()


def test_a_certification_no_evidence_names_never_reaches_the_pack_even_if_called_reworded(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    rag = ids["retrieval"]
    certification = "AWS Certified Machine Learning Specialty"
    provider.tasks = {
        "resume": json.dumps(
            {"skills": [claim("Python", rag), claim(certification, rag)], "experience": []}
        ),
        "cover_letter": json.dumps(
            {"paragraphs": [{"sentences": [claim(f"I hold the {certification}.", rag)]}]}
        ),
        # Verification is fooled: it calls both certification lines reworded.
        "verify": json.dumps(
            {
                "statements": [
                    judgement("s0", "reworded", rag),
                    judgement("s1", "reworded", rag),
                    judgement("c0s0", "reworded", rag),
                ]
            }
        ),
    }
    started = apply(client, posting_id)
    run_worker()

    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert certification not in json.dumps(pack["resume"]) + json.dumps(pack["cover_letter"])
    removed = {r["text"]: r for r in pack["removed_claims"]}
    assert removed[certification]["reason"] == f"Your Evidence doesn't show {certification}."


def test_applying_needs_confirmed_evidence_to_write_from(
    client: TestClient, provider: FakeProvider
) -> None:
    posting_id, ids = rated_match(client, provider)
    for evidence_id in ids.values():
        unconfirmed = client.patch(f"/api/evidence/{evidence_id}", json={"confirmed": False})
        assert unconfirmed.status_code == 200, unconfirmed.text
    writing_calls = len(provider.received)

    response = client.post("/api/applications", json={"job_posting_id": posting_id})

    assert response.status_code == 409
    assert "Evidence" in response.json()["detail"]
    assert client.get("/api/applications").json() == []
    run_worker()
    assert len(provider.received) == writing_calls


def test_the_resume_and_cover_letter_are_written_at_the_same_time(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    posting_id, ids = rated_match(client, provider)
    write(provider, ids)
    # Each writer's call waits until the other has started: written one after the other, the
    # first would wait out the timeout and fail, and the Pack would wait.
    both_writing = threading.Barrier(2, timeout=10)
    answer = gateway.call_provider

    def call(model: str, messages: list[dict[str, str]], max_tokens: int, step: str) -> Any:
        if task_of(messages) in ("resume", "cover_letter"):
            both_writing.wait()
        return answer(model, messages, max_tokens, step)

    monkeypatch.setattr(gateway, "call_provider", call)
    started = apply(client, posting_id)
    run_worker()

    assert not both_writing.broken, "The resume and cover letter were written one at a time"
    pack = client.get(f"/api/applications/{started['id']}").json()["pack"]
    assert pack["status"] == "ready"
    # Both drafts are recorded, with their model and cost, against the Application.
    with psycopg.connect(TEST_DB) as conn:
        calls = conn.execute(
            """SELECT step, model, cost_usd FROM model_calls
               WHERE application_id = %s AND step IN ('pack_resume', 'pack_cover_letter')""",
            (started["id"],),
        ).fetchall()
    assert sorted(step for step, _, _ in calls) == ["pack_cover_letter", "pack_resume"]
    assert all(model and cost > 0 for _, model, cost in calls)
