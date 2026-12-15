"""The name and contact line never reach a model through Evidence. Only model providers, Source
responses and GitHub are faked."""

import json
from collections import Counter
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import FakeProvider
from tests.test_application_pack import (
    EDUCATION,
    PYTHON,
    RETRIEVAL,
    TEAM,
    apply,
    run_worker,
    write,
)
from tests.test_form_answers import form
from tests.test_github import repo, repos  # noqa: F401
from tests.test_rating import add_evidence, answer, rate_posting, set_profile, three_met
from tests.test_rescore import judged

NAME = "Sam Rivera"
CONTACT = "sam@example.com | 555-0100"
# Not on the saved contact line, but contact details all the same.
OTHER_EMAIL = "sam.r@example.com"
PROFILE_LINK = "github.com/sam-rivera"
PRIVATE = [NAME, "sam@example.com", "555-0100", OTHER_EMAIL, PROFILE_LINK]


def sent(provider: FakeProvider) -> str:
    return json.dumps([r["messages"] for r in provider.received])


def test_evidence_reaches_every_model_step_without_the_name_or_contact_details(
    client: TestClient,
    provider: FakeProvider,
    repos: list[dict[str, Any]],  # noqa: F811
) -> None:
    set_profile(client, education=EDUCATION, name=NAME, contact=CONTACT)
    ids = {
        "python": add_evidence(client, f"{PYTHON}, signed {NAME}"),
        "retrieval": add_evidence(client, RETRIEVAL),
        "team": add_evidence(client, TEAM),
    }
    repos[:] = [repo("rag-search", description=f"Hybrid retrieval by {NAME}")]
    assert client.post("/api/github", json={"username": "invented-person"}).status_code == 200
    assert client.post("/api/evidence/confirm-all").status_code == 200
    posting = rate_posting(client, provider, answer(*three_met(ids["retrieval"])))

    # An edit after rating, then a Rescore that judges against it.
    edited = f"{RETRIEVAL}. Contact me at {OTHER_EMAIL} or {PROFILE_LINK}"
    patched = client.patch(f"/api/evidence/{ids['retrieval']}", json={"text": edited})
    assert patched.status_code == 200, patched.text
    provider.steps["rating"] = judged("met", "met", "met", evidence=ids["retrieval"])
    assert client.post("/api/rescore", json={"job_posting_ids": [posting["id"]]}).status_code == 202
    run_worker()

    # Pack writing and Verification, then a pasted form question.
    write(provider, ids)
    application_id = apply(client, posting["id"])["id"]
    run_worker()
    form(client, application_id)
    provider.tasks["form_answers"] = json.dumps({"answers": []})
    provider.tasks["verify"] = json.dumps({"statements": []})
    client.post(
        f"/api/applications/{application_id}/form-answers/questions",
        json={"question": "Why Python?"},
    )

    messages = sent(provider)
    # Each step sent its requests: rating and the Rescore's judging pass; the resume, cover
    # letter and form answers; and Verification.
    asked = Counter(r["step"] for r in provider.received)
    assert asked["rating"] >= 2 and asked["pack"] >= 3 and asked["verification"] >= 1, asked
    # The Evidence did go, masked.
    assert "Hybrid retrieval by" in messages and "Contact me at" in messages
    for value in PRIVATE:
        assert value not in messages, value
    # The Profile still shows the Evidence as typed.
    shown = json.dumps(client.get("/api/profile").json()["evidence"])
    assert NAME in shown and OTHER_EMAIL in shown
