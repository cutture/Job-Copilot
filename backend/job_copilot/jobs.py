"""Queued work: the kinds of job, listed once, and the one way to queue them.

A misspelt kind fails the type check rather than being dropped by the worker as unknown.
"""

from typing import Any, Literal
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


def queue(conn: Any, user_id: UUID, kind: JobKind, *payloads: dict[str, Any]) -> None:
    """Queue one job of this kind for each payload, in order."""
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO jobs (user_id, kind, payload) VALUES (%s, %s, %s)",
            [(user_id, kind, Jsonb(payload)) for payload in payloads],
        )
