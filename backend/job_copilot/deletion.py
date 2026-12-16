"""Deleting a person's records: one item at a time, or everything at once.

Deletion is permanent, with no hidden copy. Three things are kept on purpose, and none holds
personal data: a deleted Source posting's ID, so a search doesn't add it back, trace IDs
waiting to be deleted at the tracing service, kept without any user, and this month's spending
ledger entries, with no link to your records, so the Monthly cap still counts them.
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_copilot import evidence_changes, jobs, pack_versions, postings, sources
from job_copilot.applied import has_application
from job_copilot.caps import MONTH_START, spenders
from job_copilot.db import EVAL_USER_ID, UserId, connect
from job_copilot.pack_versions import APPLICATION_GONE
from job_copilot.profile import EVIDENCE_GONE

router = APIRouter()

# Every table holding a person's rows, with its name in the report, in an order that deletes
# children first. A new table with a user_id column must join it; a test checks the database.
USER_TABLES = {
    "jobs": "Queued work",
    "form_answers": "Form answers",
    "keep_decisions": "Keep Anyway decisions",
    "application_packs": "Application Pack versions",
    "applications": "Applications",
    "matches": "Match ratings",
    "deleted_postings": "Deleted posting IDs",
    "job_postings": "Job Postings",
    "watchlist": "Watchlist employers",
    "searches": "Searches",
    "model_calls": "Spending ledger entries",
    "step_models": "Approved models",
    "dismissed_recommendations": "Dismissed model recommendations",
    "step_pauses": "Paused model steps",
    "check_in_email": "Check-in email settings",
    "evidence": "Evidence items",
    "profiles": "Profile",
}
# Eval Runs hold only invented data, so they stay unless the person asks for them to go.
EVAL_TABLES = {"eval_results": "Eval Case results", "eval_runs": "Eval Runs"}
# Said in every report, because no app can delete these.
NOT_DELETED = [
    "Files you downloaded stay on your computer. Delete them yourself.",
    "Model providers keep what they received under their own policies. Anthropic says it keeps "
    "API data for 30 days, or up to 2 years if a request is flagged.",
    "API keys in your .env file aren't stored by Job Copilot. Remove them yourself.",
    "Job Copilot makes no backups in local mode. Backups you made yourself aren't touched.",
]
LEDGER_NOTE = (
    "This month's spending stays in the ledger, with no link to your Applications, so it still "
    "counts towards your Monthly cap. Spending ledger entries from earlier months are deleted."
)
# Eval Runs' own spending is deleted with them, or stays with them.
EVAL_LEDGER_KEPT = "Eval Runs' spending stays with the Eval Runs."
EVAL_LEDGER_DELETED = "Eval Runs' spending is deleted with them, so it no longer counts."
ZDR_RESET = (
    "Zero Data Retention for Groq is unticked; confirm it again in Settings to use Groq for "
    "personal work."
)


class DeleteEverything(BaseModel):
    confirm: Literal["DELETE"]
    include_eval_runs: bool = False


class DeletionReport(BaseModel):
    deleted: dict[str, int]
    not_deleted: list[str]
    notes: list[str]


def _delete_applications(conn: Any, user_id: UUID, application_ids: list[Any]) -> None:
    """Delete Applications and their Packs. Their spending ledger entries stay, unlinked."""
    pack_versions.delete_versions(conn, user_id, application_ids)
    conn.execute(
        "DELETE FROM applications WHERE user_id = %s AND id = ANY(%s)",
        (user_id, application_ids),
    )


@router.delete("/api/job-postings/{posting_id}", status_code=204)
def delete_posting(posting_id: UUID, user_id: UserId) -> None:
    """Delete a Job Posting with its Match, and its Application and Pack if it has one."""
    with connect() as conn:
        posting: Any = conn.execute(
            "SELECT 1 FROM job_postings WHERE id = %s AND user_id = %s", (posting_id, user_id)
        ).fetchone()
        if posting is None:
            raise HTTPException(
                404, "This Job Posting no longer exists. Go back to Your Job Postings."
            )
        applications = conn.execute(
            "SELECT id FROM applications WHERE job_posting_id = %s AND user_id = %s",
            (posting_id, user_id),
        ).fetchall()
        _delete_applications(conn, user_id, [a["id"] for a in applications])
        postings.remove(conn, user_id, [posting_id], remember=True)


class DeletedCopies(BaseModel):
    deleted: int
    kept_for_applications: int


class SourceCopies(BaseModel):
    copies: int


def _removed_note(source: str) -> str:
    return f"Removed: {source}'s licence ended."


def _licensed(source: str) -> None:
    if source not in sources.LICENSED:
        raise HTTPException(
            404,
            "Job Copilot doesn't search that Source. Reload the page to see the Sources it does.",
        )


@router.get("/api/job-postings/from/{source}")
def count_source_copies(source: str, user_id: UserId) -> SourceCopies:
    """How many of a licensed Source's postings still hold its text."""
    _licensed(source)
    with connect() as conn:
        row: Any = conn.execute(
            """SELECT count(*) AS copies FROM job_postings
               WHERE user_id = %s AND source = %s AND text <> %s""",
            (user_id, source, _removed_note(source)),
        ).fetchone()
    return SourceCopies(copies=row["copies"])


@router.delete("/api/job-postings/from/{source}")
def delete_source_copies(source: str, user_id: UserId) -> DeletedCopies:
    """Delete every copy of a licensed Source's postings, as its terms ask if it withdraws access.

    Each posting goes with its Match. A posting with an Application keeps only its title,
    employer, links and ID, so the Application stays for the person's own tracking.
    """
    _licensed(source)
    with connect() as conn:
        found = conn.execute(
            f"""SELECT p.id, {has_application("p.id", "p.user_id")} AS applied
               FROM job_postings p WHERE p.user_id = %s AND p.source = %s FOR UPDATE""",
            (user_id, source),
        ).fetchall()
        every = [p["id"] for p in found]
        applied = [p["id"] for p in found if p["applied"]]
        # A posting with an Application stays, stripped, so it isn't removed; its queued work
        # and Match still go, as for the others.
        jobs.drop_for(conn, user_id, "job_posting_id", applied)
        conn.execute(
            "DELETE FROM matches WHERE user_id = %s AND job_posting_id = ANY(%s)",
            (user_id, applied),
        )
        conn.execute(
            """UPDATE job_postings
               SET text = %s, filter_reason = NULL, salary_note = NULL,
                   expired_at = COALESCE(expired_at, now())
               WHERE user_id = %s AND id = ANY(%s)""",
            (_removed_note(source), user_id, applied),
        )
        # The deleted postings' IDs aren't remembered either.
        kept = set(applied)
        postings.remove(conn, user_id, [i for i in every if i not in kept], remember=False)
    return DeletedCopies(deleted=len(every) - len(applied), kept_for_applications=len(applied))


@router.delete("/api/applications/{application_id}", status_code=204)
def delete_application(application_id: UUID, user_id: UserId) -> None:
    """Delete an Application and its Pack. The Job Posting and its Match stay."""
    with connect() as conn:
        found = conn.execute(
            "SELECT 1 FROM applications WHERE id = %s AND user_id = %s FOR UPDATE",
            (application_id, user_id),
        ).fetchone()
        if found is None:
            raise HTTPException(404, APPLICATION_GONE)
        _delete_applications(conn, user_id, [application_id])


@router.delete("/api/evidence/{evidence_id}", status_code=204)
def delete_evidence(evidence_id: int, user_id: UserId) -> None:
    with connect() as conn:
        deleted: Any = conn.execute(
            "DELETE FROM evidence WHERE id = %s AND user_id = %s RETURNING text, github_repo",
            (evidence_id, user_id),
        ).fetchone()
        if deleted is None:
            raise HTTPException(404, EVIDENCE_GONE)
        if deleted["github_repo"]:
            # A refresh from GitHub never adds a deleted repository back.
            conn.execute(
                """UPDATE profiles SET github_skipped = array_append(github_skipped, %s)
                   WHERE user_id = %s""",
                (deleted["github_repo"], user_id),
            )
        evidence_changes.deleted(conn, user_id, evidence_id, deleted["text"])


@router.post("/api/delete-everything")
def delete_everything(request: DeleteEverything, user_id: UserId) -> DeletionReport:
    """Delete every record of the person's. The typed DELETE is checked by the request model."""
    # Eval Runs' spending belongs to the owner's invented eval person, and goes with Eval Runs.
    with_evals = request.include_eval_runs and EVAL_USER_ID in spenders(user_id)
    ledger = [user_id, EVAL_USER_ID] if with_evals else [user_id]
    with connect() as conn:
        # Evidence first, as a rating's or Pack's save takes it, so the two can't deadlock.
        conn.execute("SELECT 1 FROM evidence WHERE user_id = %s FOR UPDATE", (user_id,))
        traces: Any = conn.execute(
            """SELECT count(DISTINCT trace_id) AS traces FROM model_calls
               WHERE user_id = ANY(%s) AND trace_id IS NOT NULL""",
            (ledger,),
        ).fetchone()
        conn.execute(
            """INSERT INTO trace_deletions (trace_id)
               SELECT trace_id FROM model_calls WHERE user_id = ANY(%s) AND trace_id IS NOT NULL
               ON CONFLICT DO NOTHING""",
            (ledger,),
        )
        # The person's own spending this month stays, unlinked, so deleting their records can't
        # let paid calls pass the cap; its trace IDs were queued for deletion above.
        conn.execute(
            f"""UPDATE model_calls SET application_id = NULL, trace_id = NULL
                WHERE user_id = %s AND created_at >= {MONTH_START}""",
            (user_id,),
        )
        ledger_label = USER_TABLES["model_calls"]
        deleted = {
            ledger_label: conn.execute(
                f"DELETE FROM model_calls WHERE user_id = %s AND created_at < {MONTH_START}",
                (user_id,),
            ).rowcount
        }
        tables = USER_TABLES | (EVAL_TABLES if request.include_eval_runs else {})
        for table, label in tables.items():
            if table != "model_calls":
                deleted[label] = conn.execute(
                    f"DELETE FROM {table} WHERE user_id = %s", (user_id,)
                ).rowcount
        # A new start confirms Zero Data Retention again and isn't held back by an old outage;
        # the Monthly cap amount stays, so deleting never raises it back to the default.
        zdr: Any = conn.execute(
            "SELECT groq_zdr_confirmed FROM users WHERE id = %s", (user_id,)
        ).fetchone()
        conn.execute(
            """UPDATE users SET groq_zdr_confirmed = false, paid_unavailable_until = NULL,
                   paid_unavailable_reason = NULL
               WHERE id = %s""",
            (user_id,),
        )
        # Eval Runs' spending, this month's too, goes with them when they're deleted.
        eval_spending_deleted = (
            with_evals
            and conn.execute("DELETE FROM model_calls WHERE user_id = %s", (EVAL_USER_ID,)).rowcount
        )
        deleted[ledger_label] += eval_spending_deleted or 0
        eval_spending_kept = (
            not with_evals
            and EVAL_USER_ID in spenders(user_id)
            and conn.execute(
                "SELECT 1 FROM model_calls WHERE user_id = %s LIMIT 1", (EVAL_USER_ID,)
            ).fetchone()
        )
    not_deleted = list(NOT_DELETED)
    if traces["traces"]:
        # ponytail: the IDs wait in trace_deletions until the trace deletion job sends them, at
        # most 50 a day under Langfuse's limit.
        not_deleted.insert(
            0,
            f"{traces['traces']} traces at Langfuse are queued for deletion, up to 50 a day. "
            "They hold masked records of each model call, never your resume text.",
        )
    note = LEDGER_NOTE
    if eval_spending_kept:
        note += f" {EVAL_LEDGER_KEPT}"
    elif eval_spending_deleted:
        note += f" {EVAL_LEDGER_DELETED}"
    notes = [note, ZDR_RESET] if zdr and zdr["groq_zdr_confirmed"] else [note]
    return DeletionReport(deleted=deleted, not_deleted=not_deleted, notes=notes)
