"""Form answers: questions from Greenhouse or common fields, answered from Evidence under the
same Claim rules as the documents. Only model providers and Sources are faked."""

import json
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from job_copilot import form_answers, gateway, sources
from job_copilot.db import SEEDED_USER_ID
from tests.conftest import TEST_DB, FakeProvider
from tests.test_application_pack import PYTHON, RETRIEVAL, TEAM
from tests.test_review_and_record import ready_pack

WHY = "Why do you want to join Example Labs?"
LEAD = "Describe your experience leading a team of 20."
FORM: dict[str, Any] = {
    "questions": [
        {
            "label": "First Name",
            "required": True,
            "fields": [{"name": "first_name", "type": "input_text"}],
        },
        {
            "label": "Last Name",
            "required": True,
            "fields": [{"name": "last_name", "type": "input_text"}],
        },
        {"label": "Email", "required": True, "fields": [{"name": "email", "type": "input_text"}]},
        {"label": "Phone", "fields": [{"name": "phone", "type": "input_text"}]},
        {
            "label": "Resume/CV",
            "required": True,
            "fields": [
                {"name": "resume", "type": "input_file"},
                {"name": "resume_text", "type": "textarea"},
            ],
        },
        {"label": "LinkedIn Profile", "fields": [{"name": "question_1", "type": "input_text"}]},
        {"label": WHY, "required": True, "fields": [{"name": "question_2", "type": "textarea"}]},
        {
            "label": "Are you legally authorized to work in the United Kingdom?",
            "required": True,
            "fields": [
                {
                    "name": "question_3",
                    "type": "multi_value_single_select",
                    "values": [{"label": "Yes", "value": 1}, {"label": "No", "value": 0}],
                }
            ],
        },
        {"label": "Tracking", "fields": [{"name": "gh_src", "type": "input_hidden"}]},
    ],
    "compliance": [
        {
            "type": "eeoc",
            "questions": [
                {
                    "label": "Gender",
                    "fields": [{"name": "gender", "type": "multi_value_single_select"}],
                },
                {
                    "label": "Veteran Status",
                    "fields": [{"name": "veteran_status", "type": "multi_value_single_select"}],
                },
            ],
        }
    ],
}


def test_each_greenhouse_question_gets_its_way_of_being_answered() -> None:
    found = [(q.question, q.kind, q.field) for q in form_answers.greenhouse_questions(FORM)]

    assert found == [
        ("First Name", "contact", "first_name"),
        ("Last Name", "contact", "last_name"),
        ("Email", "contact", "email"),
        ("Phone", "contact", "phone"),
        ("Resume/CV", "attach", None),
        ("LinkedIn Profile", "yourself", None),
        (WHY, "write", None),
        ("Are you legally authorized to work in the United Kingdom?", "yourself", None),
        ("Gender", "demographic", None),
        ("Veteran Status", "demographic", None),
    ]


def as_greenhouse(application_id: str) -> None:
    """Make the Application's posting one found on a Watchlist employer's Greenhouse Source."""
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        [watch_id] = conn.execute(
            """INSERT INTO watchlist (user_id, source, api_host, token, name)
               VALUES (%s, 'Greenhouse', 'boards-api.greenhouse.io', 'examplelabs', 'Example Labs')
               RETURNING id""",
            (SEEDED_USER_ID,),
        ).fetchone()  # type: ignore[misc]
        conn.execute(
            """UPDATE job_postings p SET source = 'Greenhouse', external_id = '4001',
                                         watchlist_id = %s
               FROM applications a WHERE a.job_posting_id = p.id AND a.id = %s""",
            (watch_id, application_id),
        )


@pytest.fixture
def greenhouse(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    fetched: list[str] = []

    def fetch(url: str) -> Any:
        fetched.append(url)
        return FORM

    monkeypatch.setattr(sources, "fetch_json", fetch)
    return fetched


def form(client: TestClient, application_id: str) -> Any:
    response = client.get(f"/api/applications/{application_id}/form-answers")
    assert response.status_code == 200, response.text
    return response.json()


def by_question(view: Any) -> dict[str, Any]:
    return {a["question"]: a for a in view["answers"]}


def evidence_ids(client: TestClient) -> dict[str, int]:
    return {e["text"]: e["id"] for e in client.get("/api/profile").json()["evidence"]}


def test_a_greenhouse_form_is_fetched_once_and_contact_fields_come_from_the_profile(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id = ready_pack(client, provider)
    as_greenhouse(application_id)

    view = form(client, application_id)
    form(client, application_id)

    assert greenhouse == [
        "https://boards-api.greenhouse.io/v1/boards/examplelabs/jobs/4001?questions=true"
    ]
    assert "Greenhouse form" in view["note"]
    answers = by_question(view)
    assert (answers["First Name"]["value"], answers["Last Name"]["value"]) == ("Sam", "Rivera")
    assert answers["Email"]["value"] == "sam@example.com"
    assert answers["Are you legally authorized to work in the United Kingdom?"]["options"] == [
        "Yes",
        "No",
    ]
    assert answers["Gender"]["kind"] == "demographic" and answers["Gender"]["sentences"] is None


def test_a_pasted_posting_or_an_unreachable_source_offers_the_common_fields(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    application_id = ready_pack(client, provider)
    pasted = form(client, application_id)
    assert [a["question"] for a in pasted["answers"]] == [q for q, _, _ in form_answers.COMMON]

    def down(url: str) -> Any:
        raise httpx.ConnectError("down")

    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DELETE FROM form_answers")
    as_greenhouse(application_id)
    monkeypatch.setattr(sources, "fetch_json", down)

    unreachable = form(client, application_id)
    assert "Greenhouse didn't answer" in unreachable["note"]
    assert len(unreachable["answers"]) == len(form_answers.COMMON)


def test_answers_are_written_from_evidence_and_unsupported_sentences_are_taken_out(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id = ready_pack(client, provider)
    as_greenhouse(application_id)
    why = by_question(form(client, application_id))[WHY]["id"]
    ids = evidence_ids(client)
    provider.received.clear()
    provider.tasks["form_answers"] = json.dumps(
        {
            "answers": [
                {
                    "id": f"q{why}",
                    "sentences": [
                        {
                            "text": "I have shipped retrieval systems to production.",
                            "evidence": [ids[RETRIEVAL]],
                        },
                        {"text": "I led a team of 20 engineers.", "evidence": []},
                    ],
                }
            ]
        }
    )
    provider.tasks["verify"] = json.dumps(
        {
            "statements": [
                {"id": f"q{why}s0", "verdict": "reworded", "evidence": [ids[RETRIEVAL]]},
                {"id": f"q{why}s1", "verdict": "invented", "evidence": []},
            ]
        }
    )

    view = client.post(f"/api/applications/{application_id}/form-answers/prepare").json()

    answer = by_question(view)[WHY]
    assert [s["text"] for s in answer["sentences"]] == [
        "I have shipped retrieval systems to production."
    ]
    assert answer["sentences"][0]["evidence"][0]["text"] == RETRIEVAL
    assert [(r["text"], r["kind"]) for r in answer["removed"]] == [
        ("I led a team of 20 engineers.", "invented")
    ]
    # Only the free-text question is written; contact fields never reach a model.
    sent = json.dumps([r["messages"] for r in provider.received])
    assert "Sam Rivera" not in sent and "sam@example.com" not in sent
    assert "LinkedIn" not in sent and "authorized to work" not in sent and "Gender" not in sent


def test_a_pasted_question_is_answered_masked_and_sorted_like_the_forms_own(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    form(client, application_id)

    def answered(question: str) -> Any:
        return client.post(
            f"/api/applications/{application_id}/form-answers/questions",
            json={"question": question},
        )

    provider.received.clear()
    provider.tasks["form_answers"] = json.dumps({"answers": []})
    provider.tasks["verify"] = json.dumps({"statements": []})
    # A GitHub link makes a question one about yourself, so only an email can reach a model.
    question = "Sam Rivera, why Python? Write to inbox@example.com"
    view = answered(question).json()
    pasted = view["answers"][-1]
    assert pasted["question"] == question
    # Nothing in the Evidence answered it, so it says so rather than inventing one.
    assert pasted["sentences"] == []
    sent = json.dumps([r["messages"] for r in provider.received])
    for value in ["Sam Rivera", "inbox@example.com"]:
        assert value not in sent, value

    salary = answered("What are your salary expectations?").json()["answers"][-1]
    pronouns = answered("What are your pronouns?").json()["answers"][-1]
    assert (salary["kind"], pronouns["kind"]) == ("yourself", "demographic")
    assert answered("   ").status_code == 422

    kept = client.delete(f"/api/applications/{application_id}/form-answers/{salary['id']}")
    assert salary["question"] not in [a["question"] for a in kept.json()["answers"]]


def test_form_answers_go_with_their_application(client: TestClient, provider: FakeProvider) -> None:
    application_id = ready_pack(client, provider)
    form(client, application_id)

    client.delete(f"/api/applications/{application_id}")

    with psycopg.connect(TEST_DB) as conn:
        assert conn.execute("SELECT count(*) FROM form_answers").fetchone() == (0,)


def test_the_export_holds_each_applications_form_answers(
    client: TestClient, provider: FakeProvider
) -> None:
    import io
    import zipfile

    application_id = ready_pack(client, provider)
    form(client, application_id)

    with zipfile.ZipFile(io.BytesIO(client.get("/api/export").content)) as export:
        [name] = [n for n in export.namelist() if n.endswith("form-answers.json")]
        questions = [a["question"] for a in json.loads(export.read(name))]
    assert questions == [q for q, _, _ in form_answers.COMMON]


@pytest.mark.parametrize(
    "label",
    [
        "What's the name you'd prefer us to use throughout the interview process?",
        "It is important to us to create an accessible and inclusive interview process. Do you "
        "need any accommodations?",
        "Will you now or in the future require sponsorship for a visa?",
    ],
)
def test_personal_questions_on_real_forms_are_left_for_the_person(label: str) -> None:
    question = form_answers.classify(label, [{"name": "question_9", "type": "textarea"}])

    assert question.kind == "yourself"


@pytest.mark.parametrize(
    "label",
    [
        "How do you debug race conditions?",
        "Describe a high availability system you built.",
        "Tell us about an authorization system you designed.",
        "How do you make user interfaces accessible?",
        "What's your experience with location-based services?",
        "Have you worked on legal tech products?",
        "How do you refer to past incidents in a postmortem?",
    ],
)
def test_technical_questions_that_share_a_word_with_personal_ones_are_still_written(
    label: str,
) -> None:
    assert form_answers.classify(label, [{"name": "q", "type": "textarea"}]).kind == "write"


@pytest.mark.parametrize(
    "label",
    [
        "What is your nationality?",
        "What is your marital status?",
        "What is your religion?",
        "When were you born?",
        "What is your race or ethnicity?",
    ],
)
def test_questions_nothing_may_write_are_always_left_blank(label: str) -> None:
    assert form_answers.classify(label, [{"name": "q", "type": "textarea"}]).kind == "demographic"


def test_greenhouse_is_asked_again_after_an_outage_until_an_answer_is_written(
    client: TestClient, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    application_id = ready_pack(client, provider)
    as_greenhouse(application_id)
    up = False

    def fetch(url: str) -> Any:
        if not up:
            raise httpx.ConnectError("down")
        return FORM

    monkeypatch.setattr(sources, "fetch_json", fetch)
    first = form(client, application_id)
    assert "Greenhouse didn't answer" in first["note"]
    # The note stays true on a later visit, while Greenhouse is still down.
    assert form(client, application_id)["note"] == first["note"]

    up = True
    again = form(client, application_id)

    assert again["note"] == form_answers.GREENHOUSE_FORM
    assert "First Name" in by_question(again)


def test_a_greenhouse_url_is_built_only_from_checked_parts(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id = ready_pack(client, provider)
    as_greenhouse(application_id)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("UPDATE job_postings SET external_id = '４００１'")

    view = form(client, application_id)

    assert greenhouse == []
    assert view["note"] == form_answers.OFF_WATCHLIST


def test_an_unusable_model_answer_is_reported_as_such(
    client: TestClient, provider: FakeProvider
) -> None:
    application_id = ready_pack(client, provider)
    form(client, application_id)
    provider.tasks["form_answers"] = "not JSON at all"

    response = client.post(f"/api/applications/{application_id}/form-answers/prepare")

    assert response.status_code == 502
    assert response.json()["detail"].startswith("The model's answer couldn't be used")


SHIPPED = "I have shipped retrieval systems to production."
TEAMWORK = "I have built retrieval systems as one of a team of six."
PYTHON_YEARS = "I have written Python professionally since 2021."


def to_answer(client: TestClient, provider: FakeProvider) -> tuple[str, dict[str, int]]:
    """An Application whose answer, once written, cites retrieval alone, retrieval and the team,
    and Python."""
    application_id = ready_pack(client, provider)
    as_greenhouse(application_id)
    why = by_question(form(client, application_id))[WHY]["id"]
    ids = evidence_ids(client)
    cites = [[ids[RETRIEVAL]], [ids[RETRIEVAL], ids[TEAM]], [ids[PYTHON]]]
    texts = [SHIPPED, TEAMWORK, PYTHON_YEARS]
    provider.tasks["form_answers"] = json.dumps(
        {
            "answers": [
                {
                    "id": f"q{why}",
                    "sentences": [
                        {"text": t, "evidence": c} for t, c in zip(texts, cites, strict=True)
                    ],
                }
            ]
        }
    )
    provider.tasks["verify"] = json.dumps(
        {
            "statements": [
                {"id": f"q{why}s{n}", "verdict": "reworded", "evidence": c}
                for n, c in enumerate(cites)
            ]
        }
    )
    return application_id, ids


def prepare(client: TestClient, application_id: str) -> dict[str, Any]:
    response = client.post(f"/api/applications/{application_id}/form-answers/prepare")
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = by_question(response.json())[WHY]
    return answer


def answered(client: TestClient, provider: FakeProvider) -> tuple[str, dict[str, int]]:
    application_id, ids = to_answer(client, provider)
    assert [s["text"] for s in prepare(client, application_id)["sentences"]] == [
        SHIPPED,
        TEAMWORK,
        PYTHON_YEARS,
    ]
    return application_id, ids


def cited(sentence: dict[str, Any]) -> list[tuple[str, bool]]:
    return [(e["text"], e["deleted"]) for e in sentence["evidence"]]


def test_deleting_evidence_takes_it_out_of_written_form_answers(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id, ids = answered(client, provider)

    assert client.delete(f"/api/evidence/{ids[RETRIEVAL]}").status_code == 204

    answer = by_question(form(client, application_id))[WHY]
    # Its only Evidence gone, the sentence is taken out; one with Evidence left keeps that.
    assert {s["text"]: cited(s) for s in answer["sentences"]} == {
        TEAMWORK: [(TEAM, False)],
        PYTHON_YEARS: [(PYTHON, False)],
    }
    assert [(r["text"], r["kind"]) for r in answer["removed"]] == [(SHIPPED, "evidence_deleted")]
    assert answer["removed"][0]["reason"] == "Its Evidence was deleted from your Profile."


def test_a_submitted_applications_form_answers_keep_every_sentence_as_sent(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id, ids = answered(client, provider)
    base = f"/api/applications/{application_id}"
    assert client.put(f"{base}/review", json={"reviewed": True}).status_code == 200
    assert client.post(f"{base}/submitted").status_code == 200

    assert client.delete(f"/api/evidence/{ids[RETRIEVAL]}").status_code == 204

    answer = by_question(form(client, application_id))[WHY]
    assert {s["text"]: cited(s) for s in answer["sentences"]} == {
        SHIPPED: [(RETRIEVAL, True)],
        TEAMWORK: [(RETRIEVAL, True), (TEAM, False)],
        PYTHON_YEARS: [(PYTHON, False)],
    }
    assert answer["removed"] == []


def test_deleting_evidence_no_answer_cites_leaves_form_answers_as_they_were(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id, _ = answered(client, provider)
    before = form(client, application_id)
    unused = client.post("/api/evidence", json={"text": "Gave a talk on search"}).json()["id"]

    assert client.delete(f"/api/evidence/{unused}").status_code == 204

    assert form(client, application_id) == before


def test_an_answer_that_loses_every_sentence_stays_written_and_empty(
    client: TestClient, provider: FakeProvider, greenhouse: list[str]
) -> None:
    application_id, ids = answered(client, provider)

    for item in (RETRIEVAL, TEAM, PYTHON):
        assert client.delete(f"/api/evidence/{ids[item]}").status_code == 204

    answer = by_question(form(client, application_id))[WHY]
    # Written, with nothing left: not back to unwritten.
    assert answer["sentences"] == []
    assert sorted(r["text"] for r in answer["removed"]) == sorted([SHIPPED, TEAMWORK, PYTHON_YEARS])


def test_evidence_deleted_while_form_answers_are_written_is_taken_out_before_theyre_saved(
    client: TestClient,
    provider: FakeProvider,
    greenhouse: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application_id, ids = to_answer(client, provider)
    answer_model = gateway.call_provider

    def delete_while_writing(
        model: str, messages: list[dict[str, str]], tokens: int, step: str
    ) -> Any:
        if '"task": "form_answers"' in messages[-1]["content"]:
            assert client.delete(f"/api/evidence/{ids[RETRIEVAL]}").status_code == 204
        return answer_model(model, messages, tokens, step)

    monkeypatch.setattr(gateway, "call_provider", delete_while_writing)

    answer = prepare(client, application_id)

    assert {s["text"]: cited(s) for s in answer["sentences"]} == {
        TEAMWORK: [(TEAM, False)],
        PYTHON_YEARS: [(PYTHON, False)],
    }
    assert [(r["text"], r["kind"]) for r in answer["removed"]] == [(SHIPPED, "evidence_deleted")]
    assert by_question(form(client, application_id))[WHY]["sentences"] == answer["sentences"]
