"""Something the screen asked for that no longer exists: the reply says what to do next."""

import pytest
from fastapi.testclient import TestClient

from job_copilot import applications, challengers, pack_versions, postings

GONE = "00000000-0000-0000-0000-00000000dead"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", f"/api/applications/{GONE}"),
        ("GET", f"/api/applications/{GONE}/resume.docx"),
        ("GET", f"/api/applications/{GONE}/form-answers"),
        ("DELETE", f"/api/applications/{GONE}"),
        ("DELETE", f"/api/job-postings/{GONE}"),
        ("DELETE", "/api/evidence/999999"),
        ("PATCH", "/api/evidence/999999"),
        ("GET", "/api/job-postings/from/no-such-source"),
        ("POST", "/api/watchlist/feeds/no-such-feed"),
        ("DELETE", f"/api/watchlist/{GONE}"),
        ("GET", "/api/eval-runs/999999"),
    ],
)
def test_a_missing_item_says_where_to_go_next(client: TestClient, method: str, path: str) -> None:
    body = {"confirmed": True} if method == "PATCH" else None
    response = client.request(method, path, json=body)

    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail.endswith(".") and ("Go back to" in detail or "Reload the page" in detail)


@pytest.mark.parametrize(
    "message",
    [
        pack_versions.NOT_READY,
        pack_versions.NO_PACK,
        pack_versions.NOT_KEPT,
        pack_versions.PACK_NOT_WAITING,
        applications.ONLY_RATED,
        postings.NOT_WAITING_TO_RATE,
        challengers.NOT_RECOMMENDED,
    ],
)
def test_a_refusal_the_screen_shows_says_what_to_do_next(message: str) -> None:
    assert "reload the page" in message.casefold()
