"""Adding, confirming and correcting Evidence. Each change goes to evidence_changes, which
marks the Matches it may affect. Deleting an item is in deletion.py, with every other deletion
and its rules, such as GitHub never adding a deleted repository back."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_copilot import evidence_changes
from job_copilot.db import UserId, connect
from job_copilot.profile import (
    EVIDENCE_COLUMNS,
    EVIDENCE_GONE,
    EvidenceChange,
    EvidenceItem,
    NewEvidence,
)

router = APIRouter()


@router.post("/api/evidence", status_code=201)
def add_evidence(item: NewEvidence, user_id: UserId) -> EvidenceItem:
    with connect() as conn:
        row: Any = conn.execute(
            f"""INSERT INTO evidence (user_id, origin, text, confirmed)
                VALUES (%s, 'self_reported', %s, true) RETURNING {EVIDENCE_COLUMNS}""",
            (user_id, item.text),
        ).fetchone()
        evidence_changes.added(conn, user_id, [item.text])
    return EvidenceItem(**row)


class ConfirmedCount(BaseModel):
    confirmed: int


@router.post("/api/evidence/confirm-all")
def confirm_all(user_id: UserId) -> ConfirmedCount:
    with connect() as conn:
        rows = conn.execute(
            """UPDATE evidence SET confirmed = true
               WHERE user_id = %s AND NOT confirmed RETURNING text""",
            (user_id,),
        ).fetchall()
        evidence_changes.added(conn, user_id, [row["text"] for row in rows])
    return ConfirmedCount(confirmed=len(rows))


@router.patch("/api/evidence/{evidence_id}")
def change_evidence(evidence_id: int, change: EvidenceChange, user_id: UserId) -> EvidenceItem:
    # Correcting an item's text confirms it, because the person has now checked it.
    confirmed = True if change.text is not None else change.confirmed
    with connect() as conn:
        before: Any = conn.execute(
            "SELECT text, confirmed FROM evidence WHERE id = %s AND user_id = %s FOR UPDATE",
            (evidence_id, user_id),
        ).fetchone()
        row: Any = conn.execute(
            f"""UPDATE evidence SET text = COALESCE(%s, text),
                   confirmed = COALESCE(%s, confirmed)
                WHERE id = %s AND user_id = %s RETURNING {EVIDENCE_COLUMNS}""",
            (change.text, confirmed, evidence_id, user_id),
        ).fetchone()
        # Newly confirmed, or corrected to say something new.
        if row and row["confirmed"] and (not before["confirmed"] or row["text"] != before["text"]):
            evidence_changes.added(conn, user_id, [row["text"]])
    if row is None:
        raise HTTPException(404, EVIDENCE_GONE)
    return EvidenceItem(**row)
