"""The Job Posting lifecycle: queuing Filter, the Filter job that sets a posting's status, when
its rating follows, rating retry, and the rating state the list shows.

It alone writes a posting's status, so the rules for moving between them live here. A new
posting takes the column's default status, so pasting one and saving a search's stay with
their modules. Filter reads the facts and decides; this module records what it decided and
what happens next.
"""

from typing import Any
from uuid import UUID

from fastapi import HTTPException

from job_copilot import filter, jobs, profile, rating
from job_copilot.applied import has_application
from job_copilot.db import connect
from job_copilot.sources import MAX_TITLE_LENGTH

# After a preference change, Filter runs again on these; otherwise only on those it couldn't read.
AFTER_PREFERENCE_CHANGE = ["received", "filtered", "model_unavailable", "not_rated"]
MODEL_COULDNT_READ = ["model_unavailable"]

NOT_WAITING_TO_RATE = (
    "This Job Posting isn't waiting to be rated again. Reload the page to see it as it is now."
)

# What the list shows of posting `p`'s rating, with its Match `m`.
RATING_STATE = f"""CASE WHEN p.status <> 'received' THEN NULL
                        WHEN m.job_posting_id IS NOT NULL THEN 'rated'
                        WHEN {rating.RATING_QUEUED} THEN 'rating'
                        ELSE 'waiting' END"""


def queue_processing(conn: Any, user_id: UUID, *posting_ids: Any) -> None:
    """Queue processing for each posting, in order, in one batch."""
    jobs.queue(conn, user_id, "process_posting", *({"job_posting_id": str(p)} for p in posting_ids))


def remove(conn: Any, user_id: UUID, posting_ids: list[Any], *, remember: bool) -> None:
    """Remove Job Postings, in the caller's transaction and in this order: drop their queued
    work so a worker never writes them back, delete their Matches, remember those a Source listed
    when asked so a search doesn't add them back, then delete them."""
    jobs.drop_for(conn, user_id, "job_posting_id", posting_ids)
    conn.execute(
        "DELETE FROM matches WHERE user_id = %s AND job_posting_id = ANY(%s)",
        (user_id, posting_ids),
    )
    if remember:
        conn.execute(
            """INSERT INTO deleted_postings (user_id, source, external_id)
               SELECT p.user_id, p.source, p.external_id FROM job_postings p
               WHERE p.user_id = %s AND p.id = ANY(%s) AND p.external_id <> ''
               ON CONFLICT DO NOTHING""",
            (user_id, posting_ids),
        )
    conn.execute(
        "DELETE FROM job_postings WHERE user_id = %s AND id = ANY(%s)", (user_id, posting_ids)
    )


def filter_again(conn: Any, user_id: UUID, window: int, statuses: list[str]) -> None:
    """Run Filter again on postings with these statuses still in the Search Window."""
    # A posting the person has applied to keeps its rating.
    rows = conn.execute(
        f"""UPDATE job_postings SET status = 'queued', filter_reason = NULL, nearby = false
           WHERE user_id = %s AND expired_at IS NULL
             AND NOT {has_application("job_postings.id", "job_postings.user_id")}
             AND status = ANY(%s)
             AND COALESCE(posted_on, created_at::date) >= current_date - %s
           RETURNING id, COALESCE(posted_on, created_at::date) AS posted""",
        (user_id, statuses, window),
    ).fetchall()
    # Newest first, so a search's Nearby places go to its newest postings again.
    newest_first = sorted(rows, key=lambda r: r["posted"], reverse=True)
    queue_processing(conn, user_id, *(row["id"] for row in newest_first))


# --- The Filter job ----------------------------------------------------------------------


def _clean_title(answer: str) -> str | None:
    """Model output is untrusted: keep one short line with no control characters."""
    for line in answer.splitlines():
        title = profile.strip_controls(line)
        if title:
            return title[:MAX_TITLE_LENGTH]
    return None


def _write(
    conn: Any,
    user_id: UUID,
    posting_id: str,
    *,
    status: str,
    reason: str | None,
    title: str | None = None,
    posting_type: str | None = None,
    salary_note: str | None = None,
    nearby: bool = False,
) -> None:
    conn.execute(
        # A Source gives its own title; only pasted postings need the model's.
        """UPDATE job_postings SET status = %s, filter_reason = %s,
                   title = CASE WHEN external_id IS NULL THEN COALESCE(%s, title) ELSE title END,
                   posting_type = %s, salary_note = %s, nearby = %s
               WHERE id = %s AND user_id = %s""",
        (status, reason, title, posting_type, salary_note, nearby, posting_id, user_id),
    )


def process_posting(user_id: UUID, payload: dict[str, Any]) -> None:
    """Filter one posting: received for rating, or filtered with the reason."""
    posting_id = payload["job_posting_id"]
    with connect() as conn:
        posting = conn.execute(
            "SELECT text, search_id FROM job_postings WHERE id = %s AND user_id = %s",
            (posting_id, user_id),
        ).fetchone()
    if posting is None:
        return
    if not filter.is_english(posting["text"]):
        with connect() as conn:
            _write(conn, user_id, posting_id, status="filtered", reason="Not written in English")
        return
    facts = filter.read_facts(user_id, posting["text"])
    title = _clean_title(facts.title)
    if title is None:
        raise ValueError("The model returned no title")
    decision = filter.decide(facts, filter.preferences_for(user_id))
    with connect() as conn:
        decision = filter.limit_nearby(conn, user_id, posting_id, decision)
        _write(
            conn,
            user_id,
            posting_id,
            status="received" if decision.passed else "filtered",
            reason=decision.reason,
            title=title,
            posting_type=facts.posting_type,
            salary_note=decision.salary_note,
            nearby=decision.nearby_place is not None,
        )
        # A pasted posting is rated at once; a search's wait for the rest of its run.
        if decision.passed and posting["search_id"] is None:
            rating.queue_rating(conn, user_id, posting_id)


def posting_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE job_postings SET status = 'model_unavailable' WHERE id = %s AND user_id = %s",
            (payload["job_posting_id"], user_id),
        )


def after_filter(user_id: UUID, payload: dict[str, Any]) -> None:
    """Filter on a search's posting may be the last step before its ratings start."""
    with connect() as conn:
        row = conn.execute(
            "SELECT search_id FROM job_postings WHERE id = %s AND user_id = %s",
            (payload["job_posting_id"], user_id),
        ).fetchone()
    if row is not None and row["search_id"] is not None:
        rating.queue_ratings(user_id)


def after_search(user_id: UUID, payload: dict[str, Any]) -> None:
    """A search may be the last step before its ratings start."""
    rating.queue_ratings(user_id)


# --- Rating ------------------------------------------------------------------------------


def rating_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE job_postings SET status = 'not_rated' WHERE id = %s AND user_id = %s",
            (payload["job_posting_id"], user_id),
        )


def retry_rating(user_id: UUID, posting_id: UUID) -> None:
    """Rate a posting that couldn't be rated again, starting a paused rating step at once."""
    with connect() as conn:
        updated = conn.execute(
            """UPDATE job_postings SET status = 'received'
               WHERE id = %s AND user_id = %s AND status = 'not_rated'""",
            (posting_id, user_id),
        ).rowcount
        # A posting waiting for a Retry has no Match yet, so its rating is queued as it is.
        if updated:
            jobs.retry(conn, user_id, "rate_match", {"job_posting_id": str(posting_id)})
    if not updated:
        raise HTTPException(409, NOT_WAITING_TO_RATE)
