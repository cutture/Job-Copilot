"""Queued work: the kinds of job, and everything about the queue. Only this module writes the
jobs table, and other modules read it through its functions and SQL, so how work is queued,
claimed and dropped changes in one place.

A misspelt kind fails the type check rather than being dropped by the worker as unknown.
"""

import json
from typing import Any, Literal, get_args
from uuid import UUID

from psycopg.types.json import Jsonb

JobKind = Literal[
    "process_posting",
    "extract_evidence",
    "rate_match",
    "rescore_match",
    "search",
    "generate_pack",
    "eval_case",
]

# The model steps each kind of job calls, so a paused step's jobs wait. An Eval Case's steps
# depend on its case, so it never waits for a pause.
STEPS_OF: dict[JobKind, tuple[str, ...]] = {
    "process_posting": ("filter",),
    "extract_evidence": ("evidence",),
    "rate_match": ("rating",),
    "rescore_match": ("rating",),
    "search": (),
    "generate_pack": ("pack", "verification"),
    "eval_case": (),
}

# The kinds of work a person can Retry, which starts their paused model steps at once.
RETRY_KINDS: tuple[JobKind, ...] = ("rate_match", "rescore_match", "generate_pack")


def can_retry(step: str) -> bool:
    """Whether a paused model step has a Retry: it's a step of work a person can Retry."""
    return any(step in STEPS_OF[kind] for kind in RETRY_KINDS)


# The record each kind of job is about, named by its key in the job's payload.
RecordKey = Literal["job_posting_id", "resume_version", "search_id", "pack_id", "run_id"]
KEY_OF: dict[JobKind, RecordKey] = {
    "process_posting": "job_posting_id",
    "extract_evidence": "resume_version",
    "rate_match": "job_posting_id",
    "rescore_match": "job_posting_id",
    "search": "search_id",
    "generate_pack": "pack_id",
    "eval_case": "run_id",
}

# Eval Cases wait behind everything else, so the person's own work goes first.
EVAL_CASE: JobKind = "eval_case"


def queue(conn: Any, user_id: UUID, kind: JobKind, *payloads: dict[str, Any]) -> None:
    """Queue one job of this kind for each payload, in order."""
    for payload in payloads:
        # A misspelt key would match nothing when the work is dropped or looked for.
        if KEY_OF[kind] not in payload:
            raise ValueError(f"A {kind} job needs {KEY_OF[kind]} in its payload")
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO jobs (user_id, kind, payload) VALUES (%s, %s, %s)",
            [(user_id, kind, Jsonb(payload)) for payload in payloads],
        )


def retry(conn: Any, user_id: UUID, kind: JobKind, *payloads: dict[str, Any]) -> None:
    """Queue work the person asked to try again, and start its paused model steps at once rather
    than waiting out the pause, in the caller's transaction. With nothing to queue, the steps
    still start, as the work is already waiting."""
    if kind not in RETRY_KINDS:
        raise ValueError(f"{kind} work has no Retry")
    queue(conn, user_id, kind, *payloads)
    conn.execute(
        "DELETE FROM step_pauses WHERE user_id = %s AND step = ANY(%s)",
        (user_id, list(STEPS_OF[kind])),
    )


def claim(conn: Any) -> Any:
    """Take the next job, anyone's: its id, user_id, kind and payload, or None.

    A paused model step's work waits, and Eval Cases come after everything else, one at a time.
    Once the caller's transaction commits the job is taken, so no other worker gets it, but it
    stays in the queue until `done`: work still running counts as queued, so ratings and Eval
    Runs wait for it."""
    job = _claim(conn, "j.kind <> %(eval)s")
    if job is None:
        # Locked, so two threads can't both see no Eval Case running and each take one.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('claim an eval case'))")
        if conn.execute(EVAL_CASE_RUNNING, (EVAL_CASE,)).fetchone() is None:
            job = _claim(conn, "j.kind = %(eval)s")
    return job


# Anyone's Eval Case is running: DeepEval isn't known to be thread-safe, and cases share a budget.
EVAL_CASE_RUNNING = "SELECT 1 FROM jobs WHERE kind = %s AND claimed_at IS NOT NULL LIMIT 1"


def _claim(conn: Any, which: str) -> Any:
    return conn.execute(
        # The next job is anyone's; the row taken is that job, of that person.
        f"""UPDATE jobs SET claimed_at = now() FROM (
               SELECT j.id, j.user_id FROM jobs j
               WHERE j.claimed_at IS NULL AND {which} AND NOT EXISTS (
                   SELECT 1 FROM step_pauses p
                   WHERE p.user_id = j.user_id AND p.paused_until > now()
                     AND p.step IN (SELECT jsonb_array_elements_text(%(steps)s::jsonb -> j.kind)))
               ORDER BY j.id FOR UPDATE SKIP LOCKED LIMIT 1
           ) claimed
           WHERE jobs.id = claimed.id AND jobs.user_id = claimed.user_id
           RETURNING jobs.id, jobs.user_id, jobs.kind, jobs.payload""",
        {"steps": json.dumps(STEPS_OF), "eval": EVAL_CASE},
    ).fetchone()


def done(conn: Any, job: Any) -> None:
    """Take a claimed job off the queue once its worker has finished it, failed or not."""
    conn.execute("DELETE FROM jobs WHERE id = %s AND user_id = %s", (job["id"], job["user_id"]))


def forget_taken(conn: Any) -> None:
    """At start, before any worker runs: drop jobs a stopped worker had taken, everyone's.

    ponytail: assumes one worker process (scale with WORKER_THREADS, not more containers), as a
    second one starting would drop jobs the first is running. A crash loses the job it was
    running, as before; retry taken jobs if that bites.
    """
    conn.execute("DELETE FROM jobs WHERE claimed_at IS NOT NULL")


def any_left(conn: Any) -> bool:
    """Whether anyone's work is still queued or running."""
    row = conn.execute("SELECT 1 FROM jobs LIMIT 1").fetchone()
    return row is not None


def drop_for(conn: Any, user_id: UUID, key: RecordKey, ids: list[Any]) -> None:
    """Drop queued work for records that are going, so a worker never writes them back."""
    # The type check catches a wrong key; this catches one built at run time.
    if key not in get_args(RecordKey):
        raise ValueError(f"No kind of job is about {key}")
    conn.execute(
        "DELETE FROM jobs WHERE user_id = %s AND payload ->> %s = ANY(%s)",
        (user_id, key, [str(i) for i in ids]),
    )


def drop_kind(conn: Any, user_id: UUID, kind: JobKind) -> None:
    """Drop the person's queued jobs of this kind, as when a newer one replaces them."""
    conn.execute("DELETE FROM jobs WHERE user_id = %s AND kind = %s", (user_id, kind))


def any_queued(conn: Any, user_id: UUID, kind: JobKind) -> bool:
    """Whether the person has a job of this kind still queued."""
    row = conn.execute(
        "SELECT 1 FROM jobs WHERE user_id = %s AND kind = %s LIMIT 1", (user_id, kind)
    ).fetchone()
    return row is not None


def queued_for(kind: JobKind, record: str, owner: str) -> str:
    """SQL that is true while a job of this kind is queued for a record, to put in a query.

    `record` and `owner` are the query's expressions for the record's id and its user_id. They
    go into the SQL as written, so they must be code such as "p.id", never input."""
    return f"""EXISTS (SELECT 1 FROM jobs j WHERE j.kind = '{kind}'
                       AND j.user_id = {owner}
                       AND j.payload ->> '{KEY_OF[kind]}' = ({record})::text)"""
