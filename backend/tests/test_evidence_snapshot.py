"""The Evidence every model step sends, taken once per step: numbered, masked, cited and checked
for what has gone since. Tested against Postgres through the snapshot's interface."""

from fastapi.testclient import TestClient

from job_copilot.db import SEEDED_USER_ID, connect
from job_copilot.evidence_snapshot import EDUCATION_NUMBER, EvidenceSnapshot
from job_copilot.pack_contents import EvidenceRef
from tests.test_rating import add_evidence, set_profile

NAME = "Sam Rivera"
CONTACT = "sam@example.com | 555-0100"


def numbers(sent: list[dict[str, object]]) -> list[object]:
    return [item["number"] for item in sent]


def test_evidence_is_numbered_by_its_id_with_education_for_writing_only(
    client: TestClient,
) -> None:
    set_profile(client, education="BSc Computer Science")
    first = add_evidence(client, "Shipped Python retrieval systems")
    second = add_evidence(client, "Led a team of four")

    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    assert numbers(snapshot.sent()) == [first, second, EDUCATION_NUMBER]
    assert numbers(snapshot.rating_view().sent()) == [first, second]
    assert snapshot.sent()[-1]["text"] == "Education: BSc Computer Science"


def test_without_education_neither_view_has_it(client: TestClient) -> None:
    only = add_evidence(client)

    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    assert numbers(snapshot.sent()) == numbers(snapshot.rating_view().sent()) == [only]


def test_only_confirmed_evidence_is_taken(client: TestClient) -> None:
    kept = add_evidence(client)
    unconfirmed = add_evidence(client, "Built a compiler")
    assert (
        client.patch(f"/api/evidence/{unconfirmed}", json={"confirmed": False}).status_code == 200
    )

    assert numbers(EvidenceSnapshot.taken(SEEDED_USER_ID).sent()) == [kept]


def test_the_name_and_contact_are_masked_in_both_views(client: TestClient) -> None:
    set_profile(client, name=NAME, contact=CONTACT, education=f"BSc, by {NAME}")
    add_evidence(client, f"Shipped retrieval systems, signed {NAME}, sam@example.com")

    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    for sent in (snapshot.sent(), snapshot.rating_view().sent()):
        text = str(sent)
        assert "Shipped retrieval systems" in text
        assert NAME not in text and "Rivera" not in text and "sam@example.com" not in text


def test_an_eval_case_is_numbered_from_one_with_no_ids(client: TestClient) -> None:
    snapshot = EvidenceSnapshot.of_case(
        SEEDED_USER_ID, ["Shipped Python", "Led a team"], "MSc Physics"
    )

    assert snapshot.sent() == [
        {"number": 1, "text": "Shipped Python"},
        {"number": 2, "text": "Led a team"},
        {"number": EDUCATION_NUMBER, "text": "Education: MSc Physics"},
    ]
    assert numbers(snapshot.rating_view().sent()) == [1, 2]
    assert snapshot.ref(1) == EvidenceRef(text="Shipped Python", origin="self_reported", id=None)
    assert snapshot.ref(EDUCATION_NUMBER).origin == "profile"


def test_an_eval_case_is_masked_with_the_persons_name(client: TestClient) -> None:
    set_profile(client, name=NAME, contact=CONTACT)

    sent = EvidenceSnapshot.of_case(SEEDED_USER_ID, [f"Wrote docs as {NAME}"], None).sent()

    assert NAME not in str(sent)


def test_only_whole_numbers_of_the_evidence_taken_are_cited(client: TestClient) -> None:
    set_profile(client, education="BSc")
    one = add_evidence(client)
    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    assert snapshot.cited([True, str(one), float(one), one, one, 999, None]) == [one]
    assert snapshot.cited(str(one)) == []
    assert snapshot.cited(None) == []
    assert snapshot.cited([EDUCATION_NUMBER]) == [EDUCATION_NUMBER]
    assert snapshot.rating_view().cited([EDUCATION_NUMBER, one]) == [one]


def test_a_cited_item_gives_its_text_and_the_evidence_a_claim_keeps(client: TestClient) -> None:
    one = add_evidence(client, "Shipped Python retrieval systems")
    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    assert snapshot.text(one) == "Shipped Python retrieval systems"
    assert snapshot.ref(one) == EvidenceRef(
        text="Shipped Python retrieval systems", origin="self_reported", id=one
    )


def test_deleted_and_unconfirmed_evidence_is_gone_since_but_a_correction_isnt(
    client: TestClient,
) -> None:
    set_profile(client, education="BSc")
    deleted = add_evidence(client, "Deleted later")
    unconfirmed = add_evidence(client, "Unconfirmed later")
    corrected = add_evidence(client, "Corrected later")
    kept = add_evidence(client, "Kept")
    snapshot = EvidenceSnapshot.taken(SEEDED_USER_ID)

    assert client.delete(f"/api/evidence/{deleted}").status_code == 204
    assert (
        client.patch(f"/api/evidence/{unconfirmed}", json={"confirmed": False}).status_code == 200
    )
    assert (
        client.patch(f"/api/evidence/{corrected}", json={"text": "Now says more"}).status_code
        == 200
    )

    with connect() as conn:
        gone = snapshot.gone_since(conn)

    assert [(item.id, item.text) for item in gone] == [
        (deleted, "Deleted later"),
        (unconfirmed, "Unconfirmed later"),
    ]
    assert kept not in [item.id for item in gone]


def test_an_eval_case_has_nothing_gone_since(client: TestClient) -> None:
    snapshot = EvidenceSnapshot.of_case(SEEDED_USER_ID, ["Shipped Python"], "BSc")

    with connect() as conn:
        assert snapshot.gone_since(conn) == []
