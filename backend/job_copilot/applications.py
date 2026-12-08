"""Applications: Apply, the Pack job, the Application screen, review and Submitted, Outcomes,
and taking deleted Evidence out of Packs.

Apply never submits anything. The Pack is written in pack_writing and its versions are kept in
pack_versions; documents are saved only after Verification, so an unverified Pack can't be shown.
"""

import json
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from job_copilot import gateway, jobs
from job_copilot.coverage import Coverage, keyword_coverage
from job_copilot.db import UserId, connect
from job_copilot.eval_runs import eval_status
from job_copilot.pack_versions import (
    APPLICATION_GONE,
    KEEPS_SENT_PACK,
    LATEST_PACK,
    NO_PACK,
    SavedPack,
    carry_kept_forward,
    changeable,
    check_ready,
    claim_to_check_again,
    latest_pack,
    listed_claims,
    next_version,
    placed_ids,
    record_keep_anyway,
    settle_check_again,
    unkeep_absent,
    version_before,
)
from job_copilot.pack_writing import (
    EMPTY_GROUP,
    WITH_HEADING,
    DraftClaim,
    DraftSection,
    ListedClaim,
    PackState,
    Removal,
    RemovedClaim,
    listed,
    pack_evidence,
    regroup,
    resume_sections,
    verify,
)
from job_copilot.profile import change_with, without_signature

# isort: off
# Re-exported for the tests that build documents, and patch the Pack writer, through here.
from job_copilot.pack_writing import (
    Claim as Claim,
    CoverLetter as CoverLetter,
    EvidenceRef as EvidenceRef,
    Group as Group,
    Resume as Resume,
    Role as Role,
    Section as Section,
    claim_kind as claim_kind,
    write_pack as write_pack,
)

# isort: on
from job_copilot.profile import strip_controls
from job_copilot.rating import RequirementView

log = logging.getLogger(__name__)
router = APIRouter()


STILL_WORKS = "Your Job Posting is saved, and everything else still works."
WAYS_FORWARD = (
    "You can retry, check your model settings, or apply with your own resume and mark it as "
    "Submitted."
)


def _failure_message(reason: str) -> str:
    """The spec's message when a Pack can't be written, with every way forward."""
    return (
        "We couldn't write this Application Pack. Our AI models aren't responding right now: "
        f"{reason}. {STILL_WORKS} {WAYS_FORWARD}"
    )


WARNINGS = {
    "model_unavailable": _failure_message(
        "every model that may receive your data failed, or is paused after failing"
    ),
    "unusable_answer": _failure_message("their answer couldn't be used"),
}
UNKNOWN_FAILURE = _failure_message("something went wrong")
NOT_REVIEWED = "Tick “I've reviewed this Application Pack” first."


Outcome = Literal["interview", "offer", "rejected", "no_response"]


class PackView(BaseModel):
    version: int
    status: Literal["generating", "waiting", "ready"]
    warning: str | None
    model: str | None
    resume: Resume | None
    cover_letter: CoverLetter | None
    removed_claims: list[ListedClaim] | None
    # For the person to read only: nothing that writes or renders a Pack uses it.
    coverage: Coverage | None = None
    # The Application's Requirements, so the person can see which Claims answer each one.
    requirements: list[RequirementView] | None = None
    # Made while evals are failing, so worth checking more closely. It never blocks anything.
    extra_care: bool = False
    # The Change Requests this version was written with, oldest first.
    change_requests: list[str] = []
    # Whether there's an earlier version to go back to.
    has_previous: bool = False
    # What a new version should cost: what writing this Application's versions has cost so far,
    # per version written, deleted ones included.
    estimate_usd: Decimal | None = None
    # The longest Change Request, in characters.
    change_request_limit: int = 0


class ApplicationView(BaseModel):
    id: UUID
    job_posting_id: UUID
    title: str
    employer: str | None
    source: str
    band: str
    rubric_version: int
    created_at: datetime
    # The employer's own page for applying, when the Source gives one.
    apply_url: str | None
    reviewed: bool
    submitted_at: datetime | None
    outcome: Outcome | None
    # Every model call made for this Application, including failed attempts' paid parts.
    cost_usd: Decimal
    # From the Profile, for the top of both files and the letter's signature.
    name: str | None
    contact: str | None
    accent_colour: str
    # A photo goes on the styled resume.
    has_photo: bool
    # None once the person has deleted it.
    pack: PackView | None


class ApplicationRow(BaseModel):
    id: UUID
    title: str
    employer: str | None
    source: str
    status: Literal["generating", "waiting", "ready", "reviewed", "submitted", "no_pack"]
    submitted_at: datetime | None
    # Submitted with the person's own resume, with no Application Pack.
    own_resume: bool
    outcome: Outcome | None
    cost_usd: Decimal
    # When a never-submitted Pack is deleted, unless the Application is opened before then.
    deletes_on: date | None


class Review(BaseModel):
    reviewed: bool


class OutcomeReport(BaseModel):
    outcome: Outcome


class NewApplication(BaseModel):
    job_posting_id: UUID


Failure = Literal["model_unavailable", "unusable_answer"]


def _wait(user_id: UUID, pack_id: int, failure: Failure | None) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE application_packs SET status = 'waiting', failure = %s
               WHERE id = %s AND user_id = %s AND status = 'generating'""",
            (failure, pack_id, user_id),
        )


def generate_pack(user_id: UUID, payload: dict[str, Any]) -> None:
    pack_id = payload["pack_id"]
    with connect() as conn:
        row: Any = conn.execute(
            """SELECT a.id, p.text, a.requirements, pack.version, pack.change_requests
               FROM application_packs pack
               JOIN applications a ON a.id = pack.application_id AND a.user_id = pack.user_id
               JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
               WHERE pack.id = %s AND pack.user_id = %s AND pack.status = 'generating'""",
            (pack_id, user_id),
        ).fetchone()
    if row is None:
        return
    evidence = pack_evidence(user_id)
    with connect() as conn:
        profile: Any = conn.execute(
            "SELECT resume_sections, custom_sections FROM profiles WHERE user_id = %s",
            (user_id,),
        ).fetchone()
    try:
        resume, letter, removed, model, draft = write_pack(
            user_id,
            row["text"],
            row["requirements"],
            evidence,
            row["id"],
            resume_sections(profile["resume_sections"], profile["custom_sections"])
            if profile
            else None,
            row["change_requests"],
        )
    except gateway.GatewayError as error:
        # No model on the Fallback List could take the call, so the Pack waits.
        log.warning("Application Pack waiting: %s", type(error).__name__)
        _wait(user_id, pack_id, "model_unavailable")
        return
    except (ValueError, KeyError, TypeError) as error:
        # Where an answer stopped being JSON, never its text.
        where = f" at character {error.pos}" if isinstance(error, json.JSONDecodeError) else ""
        log.warning("Application Pack answer unusable: %s%s", type(error).__name__, where)
        _wait(user_id, pack_id, "unusable_answer")
        return
    with connect() as conn:
        # Back to previous version may have deleted this version meanwhile; then nothing's saved.
        if not conn.execute(
            """SELECT 1 FROM application_packs
               WHERE id = %s AND user_id = %s AND status = 'generating' FOR UPDATE""",
            (pack_id, user_id),
        ).fetchone():
            return
        # Evidence deleted while the Pack was being written leaves it like any other deletion.
        still = {
            row["id"]
            for row in conn.execute(
                "SELECT id FROM evidence WHERE user_id = %s AND confirmed", (user_id,)
            ).fetchall()
        }
        for number, item in evidence.items():
            if item["id"] is not None and number not in still:
                removed += take_out_evidence(resume, letter, item["id"], item["text"], False)[1]
        resume, letter = carry_kept_forward(
            conn, user_id, row["id"], row["version"], SavedPack(resume, letter, removed, draft)
        )
        conn.execute(
            """UPDATE application_packs SET status = 'ready', resume = %s, cover_letter = %s,
                   removed_claims = %s, model = %s, draft = %s
               WHERE id = %s AND user_id = %s""",
            (
                Jsonb(resume.model_dump()),
                Jsonb(letter.model_dump()),
                Jsonb([r.model_dump() for r in removed]),
                model,
                Jsonb(draft),
                pack_id,
                user_id,
            ),
        )


def pack_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    _wait(user_id, payload["pack_id"], None)


# A Pack never submitted is deleted this long after its Application was last opened.
UNOPENED_PACK_DAYS = 90
# When Application `a`'s never-submitted Pack is deleted.
UNOPENED_PACK_DELETES_ON = f"(a.opened_at + interval '{UNOPENED_PACK_DAYS} days')::date"
# What Application `a` has cost so far.
COST = """(SELECT COALESCE(sum(c.cost_usd), 0) FROM model_calls c
           WHERE c.application_id = a.id AND c.user_id = a.user_id)"""


# --- API ---------------------------------------------------------------------------------


def queue_pack(conn: Any, user_id: UUID, pack_id: int) -> None:
    """Queue writing a Pack. With no Confirmed Evidence, refuse: raising rolls back the caller."""
    if not conn.execute(
        "SELECT 1 FROM evidence WHERE user_id = %s AND confirmed LIMIT 1", (user_id,)
    ).fetchone():
        raise HTTPException(
            409,
            "Nothing was started: an Application Pack is written only from Confirmed Evidence. "
            "Add Evidence on your Profile, or confirm what's there, then try again.",
        )
    jobs.queue(conn, user_id, "generate_pack", {"pack_id": pack_id})


def _cited_ids(resume: Resume) -> set[int]:
    return {ref.id for claim in resume.all_claims() for ref in claim.evidence if ref.id is not None}


def application_view(user_id: UUID, application_id: UUID) -> ApplicationView:
    with connect() as conn:
        row: Any = conn.execute(
            f"""SELECT a.id, a.job_posting_id, p.title, p.employer, a.source, a.band,
                       a.rubric_version, a.created_at, p.apply_url,
                       pack.reviewed_at IS NOT NULL AS reviewed, a.submitted_at, a.outcome,
                       {COST} AS cost_usd, pr.name, pr.contact,
                       COALESCE(pr.accent_colour, 'navy') AS accent_colour,
                       COALESCE(pr.photo IS NOT NULL, false) AS has_photo,
                       pack.version, pack.status, pack.failure, pack.model, pack.resume,
                       pack.cover_letter, pack.removed_claims, pack.draft, a.requirements,
                       pack.created_at AS pack_created_at, pack.change_requests,
                       (SELECT count(*) FROM application_packs v
                        WHERE v.application_id = a.id AND v.user_id = a.user_id) AS versions,
                       a.versions_written,
                       (SELECT sum(c.cost_usd) FROM model_calls c
                        WHERE c.application_id = a.id AND c.user_id = a.user_id
                          AND step IN ('pack_resume', 'pack_cover_letter', 'pack_verification'))
                         AS writing_cost
                FROM applications a
                JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
                LEFT JOIN application_packs pack
                       ON pack.id = {LATEST_PACK} AND pack.user_id = a.user_id
                LEFT JOIN profiles pr ON pr.user_id = a.user_id
                WHERE a.id = %s AND a.user_id = %s""",
            (application_id, user_id),
        ).fetchone()
        evals = eval_status(conn, user_id)
    if row is None:
        raise HTTPException(404, APPLICATION_GONE)
    ready = row["status"] == "ready"
    # A Pack made since evals started failing; it clears once a run passes.
    extra_care = bool(
        evals.failing_since
        and row["pack_created_at"]
        and row["pack_created_at"] >= evals.failing_since
    )
    waiting = row["status"] == "waiting"
    resume = Resume(**row["resume"]) if ready else None
    requirements = [RequirementView.model_validate(r) for r in row["requirements"]]
    pack = (
        None
        if row["version"] is None
        else PackView(
            version=row["version"],
            status=row["status"],
            warning=WARNINGS.get(row["failure"], UNKNOWN_FAILURE) if waiting else None,
            model=row["model"] and gateway.model_name(row["model"]),
            # Only a verified Pack's documents are ever shown.
            resume=resume,
            cover_letter=CoverLetter(**row["cover_letter"]) if ready else None,
            removed_claims=listed_claims(row) if ready else None,
            coverage=keyword_coverage(requirements, _cited_ids(resume)) if resume else None,
            requirements=requirements if ready else None,
            extra_care=extra_care,
            change_requests=row["change_requests"],
            has_previous=row["versions"] > 1,
            estimate_usd=row["writing_cost"] / row["versions_written"]
            if row["writing_cost"]
            else None,
            change_request_limit=MAX_CHANGE_REQUEST_LENGTH,
        )
    )
    return ApplicationView(
        **{f: row[f] for f in ApplicationView.model_fields if f != "pack"}, pack=pack
    )


@router.post("/api/applications", status_code=201)
def apply(new: NewApplication, user_id: UserId, response: Response) -> ApplicationView:
    """Start an Application and its Pack. Nothing is ever submitted."""
    with connect() as conn:
        match: Any = conn.execute(
            """SELECT m.band, m.requirements, m.rubric_version, p.source
               FROM matches m
               JOIN job_postings p ON p.id = m.job_posting_id AND p.user_id = m.user_id
               WHERE m.job_posting_id = %s AND m.user_id = %s""",
            (new.job_posting_id, user_id),
        ).fetchone()
        if match is None:
            raise HTTPException(409, ONLY_RATED)
        created: Any = conn.execute(
            """INSERT INTO applications (user_id, job_posting_id, source, band, requirements,
                                         rubric_version)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (user_id, job_posting_id) DO NOTHING RETURNING id""",
            (
                user_id,
                new.job_posting_id,
                match["source"],
                match["band"],
                Jsonb(match["requirements"]),
                match["rubric_version"],
            ),
        ).fetchone()
        if created is None:
            existing: Any = conn.execute(
                "SELECT id FROM applications WHERE user_id = %s AND job_posting_id = %s",
                (user_id, new.job_posting_id),
            ).fetchone()
            response.status_code = 200
            application_id = existing["id"]
        else:
            application_id = created["id"]
            pack: Any = conn.execute(
                """INSERT INTO application_packs (user_id, application_id, version)
                   VALUES (%s, %s, 1) RETURNING id""",
                (user_id, application_id),
            ).fetchone()
            queue_pack(conn, user_id, pack["id"])
    return application_view(user_id, application_id)


@router.get("/api/applications/{application_id}")
def get_application(application_id: UUID, user_id: UserId) -> ApplicationView:
    # Opening it keeps a never-submitted Pack another UNOPENED_PACK_DAYS.
    with connect() as conn:
        conn.execute(
            "UPDATE applications SET opened_at = now() WHERE id = %s AND user_id = %s",
            (application_id, user_id),
        )
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/retry", status_code=202)
def retry_pack(application_id: UUID, user_id: UserId) -> ApplicationView:
    with connect() as conn:
        latest = latest_pack(conn, user_id, application_id)
        if latest["status"] != "waiting":
            raise HTTPException(409, PACK_NOT_WAITING)
        conn.execute(
            """UPDATE application_packs SET status = 'generating', failure = NULL
               WHERE id = %s AND user_id = %s""",
            (latest["id"], user_id),
        )
        queue_pack(conn, user_id, latest["id"])
    # Retry starts paused steps again at once, rather than waiting out the pause.
    gateway.resume_steps(user_id, jobs.STEPS_OF["generate_pack"])
    return application_view(user_id, application_id)


@router.get("/api/applications")
def list_applications(user_id: UserId) -> list[ApplicationRow]:
    with connect() as conn:
        rows = conn.execute(
            f"""SELECT a.id, p.title, p.employer, a.source, a.submitted_at, a.outcome,
                       a.submitted_at IS NOT NULL AND a.submitted_pack_id IS NULL AS own_resume,
                       {COST} AS cost_usd,
                       CASE WHEN a.submitted_at IS NOT NULL THEN 'submitted'
                            WHEN pack.id IS NULL THEN 'no_pack'
                            WHEN pack.reviewed_at IS NOT NULL THEN 'reviewed'
                            ELSE pack.status END AS status,
                       CASE WHEN a.submitted_at IS NULL AND pack.id IS NOT NULL
                            THEN {UNOPENED_PACK_DELETES_ON} END AS deletes_on
                FROM applications a
                JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
                LEFT JOIN application_packs pack
                       ON pack.id = {LATEST_PACK} AND pack.user_id = a.user_id
                WHERE a.user_id = %s
                ORDER BY a.created_at DESC""",
            (user_id,),
        ).fetchall()
    return [ApplicationRow(**row) for row in rows]


ONLY_RATED = (
    "Only a rated Match can be applied to. Reload the page to see this Job Posting as it is now."
)
PACK_NOT_WAITING = "This Application Pack isn't waiting. Reload the page to see it as it is now."

NOT_CONFIRMED = (
    "Nothing was kept: Keep Anyway needs you to confirm the warning that we found no Evidence "
    "for this Claim."
)


@router.post("/api/applications/{application_id}/removed/{claim_id}/keep")
def keep_anyway(
    application_id: UUID,
    claim_id: str,
    user_id: UserId,
    body: Annotated[Any, Body()] = None,
) -> ApplicationView:
    """Keep a Removed Claim. The screen's confirmation isn't the only guard."""
    if not isinstance(body, dict) or body.get("confirmed") is not True:
        raise HTTPException(409, NOT_CONFIRMED)
    with connect() as conn:
        record_keep_anyway(conn, user_id, application_id, claim_id, kept=True)
    return application_view(user_id, application_id)


@router.delete("/api/applications/{application_id}/removed/{claim_id}/keep")
def stop_keeping(application_id: UUID, claim_id: str, user_id: UserId) -> ApplicationView:
    with connect() as conn:
        record_keep_anyway(conn, user_id, application_id, claim_id, kept=False)
    return application_view(user_id, application_id)


NOT_CHECKED = (
    "Verification couldn't run: our AI models aren't responding right now. Your Application "
    "Pack is unchanged, so try again later."
)


@router.post("/api/applications/{application_id}/removed/{claim_id}/check")
def check_again(application_id: UUID, claim_id: str, user_id: UserId) -> ApplicationView:
    """Verify one Removed Claim again against the person's Evidence now.

    It comes back, with that Evidence, only if Verification passes; otherwise its reason is
    brought up to date. The model call is made with nothing locked.
    """
    with connect() as conn:
        pack_id, drafted, in_letter = claim_to_check_again(conn, user_id, application_id, claim_id)
    candidate = DraftClaim(id=claim_id, text=drafted["text"], evidence=[])
    evidence = pack_evidence(user_id)
    alone = DraftSection(kind="custom", heading="Claim", claims=[candidate], groups=[], roles=[])
    try:
        result = verify(
            PackState(
                user_id=user_id,
                application_id=application_id,
                evidence=evidence,
                resume=[] if in_letter else [alone],
                cover_letter=[[candidate]] if in_letter else [],
                check_again=True,
            )
        )
    except (gateway.GatewayError, ValueError, KeyError, TypeError) as error:
        log.warning("Check again didn't run: %s", type(error).__name__)
        raise HTTPException(503, NOT_CHECKED) from error
    claim = Claim(text=drafted["text"], evidence=[], id=claim_id)
    with connect() as conn:
        settle_check_again(conn, user_id, application_id, pack_id, claim, result, evidence)
    return application_view(user_id, application_id)


MAX_CHANGE_REQUEST_LENGTH = 500
# Each version is written with every request so far, so the list stays short.
MAX_CHANGE_REQUESTS = 5


class ChangeRequest(BaseModel):
    request: str = Field(max_length=MAX_CHANGE_REQUEST_LENGTH)

    @field_validator("request")
    @classmethod
    def not_blank(cls, value: str) -> str:
        cleaned = strip_controls(value).strip()
        if not cleaned:
            raise ValueError("Say what should change")
        return cleaned


@router.post("/api/applications/{application_id}/changes", status_code=202)
def request_changes(
    application_id: UUID, change: ChangeRequest, user_id: UserId
) -> ApplicationView:
    """Write a new Pack version with this Change Request and every earlier one."""
    with connect() as conn:
        pack = changeable(conn, user_id, application_id)
        request = without_signature(change.request, pack["name"], pack["contact"])
        asked = [*pack["change_requests"], request]
        if len(asked) > MAX_CHANGE_REQUESTS:
            raise HTTPException(
                409,
                f"This Pack has had {MAX_CHANGE_REQUESTS} Change Requests, the most it takes. Go "
                "back to an earlier version, or delete the Pack and write a new one.",
            )
        new: Any = conn.execute(
            """INSERT INTO application_packs (user_id, application_id, version, change_requests)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (user_id, application_id, next_version(conn, user_id, application_id), Jsonb(asked)),
        ).fetchone()
        queue_pack(conn, user_id, new["id"])
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/previous")
def previous_version(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Go back to the version before the latest, deleting the latest, even one still being
    written. The version restored needs reviewing again."""
    with connect() as conn:
        pack = latest_pack(conn, user_id, application_id)
        if pack["id"] is None:
            raise HTTPException(409, NO_PACK)
        if pack["submitted_at"] is not None:
            raise HTTPException(409, KEEPS_SENT_PACK)
        earlier = version_before(conn, user_id, application_id, pack["version"])
        if earlier is None:
            raise HTTPException(409, "This is the Pack's first version, so there's none before it.")
        conn.execute(
            "DELETE FROM application_packs WHERE id = %s AND user_id = %s", (pack["id"], user_id)
        )
        drop_queued_work(conn, user_id, "pack_id", [pack["id"]])
        conn.execute(
            "UPDATE application_packs SET reviewed_at = NULL WHERE id = %s AND user_id = %s",
            (earlier["id"], user_id),
        )
    return application_view(user_id, application_id)


class KeptClaims(BaseModel):
    kept: int
    applications: int


@router.get("/api/kept-claims")
def kept_claims(user_id: UserId) -> KeptClaims:
    """Kept Claims across Applications with a ready Pack, for the Eval Runs page: totals only."""
    with connect() as conn:
        row: Any = conn.execute(
            f"""SELECT count(*) AS applications,
                       COALESCE(sum((SELECT count(*)
                                     FROM jsonb_array_elements(pack.removed_claims) r
                                     WHERE r ->> 'kept' = 'true')), 0)::int AS kept
                FROM applications a
                JOIN application_packs pack ON pack.id = {LATEST_PACK} AND pack.user_id = a.user_id
                WHERE a.user_id = %s AND pack.status = 'ready'""",
            (user_id,),
        ).fetchone()
    return KeptClaims(**row)


def check_reviewed(pack: Any) -> None:
    """Downloads and "I submitted it" stay locked until the verified Pack is reviewed."""
    check_ready(pack)
    if pack["reviewed_at"] is None:
        raise HTTPException(409, NOT_REVIEWED)


@router.put("/api/applications/{application_id}/review")
def review_pack(application_id: UUID, review: Review, user_id: UserId) -> ApplicationView:
    """The tick that unlocks downloads and "I submitted it"."""
    with connect() as conn:
        pack = latest_pack(conn, user_id, application_id)
        check_ready(pack)
        if pack["submitted_at"] is not None:
            raise HTTPException(409, "This Application is Submitted, so its review stays.")
        conn.execute(
            "UPDATE application_packs SET reviewed_at = %s WHERE id = %s AND user_id = %s",
            (datetime.now(UTC) if review.reviewed else None, pack["id"], user_id),
        )
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/submitted")
def mark_submitted(application_id: UUID, user_id: UserId) -> ApplicationView:
    """The person says they submitted it themselves; nothing here ever submits.

    A ready Pack must be reviewed first. With no ready Pack, they applied with their own resume:
    any Pack still being written, or waiting, is dropped, so none appears later.
    """
    with connect() as conn:
        pack = latest_pack(conn, user_id, application_id)
        sent = pack["id"] if pack["status"] == "ready" else None
        if sent:
            check_reviewed(pack)
        elif pack["submitted_at"] is None:
            delete_packs(conn, user_id, [application_id])
        conn.execute(
            # The version sent is kept with the Application; the others go later.
            """UPDATE applications SET submitted_at = COALESCE(submitted_at, now()),
                                        submitted_pack_id = COALESCE(submitted_pack_id, %s)
               WHERE id = %s AND user_id = %s""",
            (sent, application_id, user_id),
        )
    return application_view(user_id, application_id)


@router.put("/api/applications/{application_id}/outcome")
def report_outcome(application_id: UUID, report: OutcomeReport, user_id: UserId) -> ApplicationView:
    with connect() as conn:
        if latest_pack(conn, user_id, application_id)["submitted_at"] is None:
            raise HTTPException(409, "Mark the Application as Submitted first.")
        conn.execute(
            """UPDATE applications SET outcome = %s, outcome_at = now()
               WHERE id = %s AND user_id = %s""",
            (report.outcome, application_id, user_id),
        )
    return application_view(user_id, application_id)


# --- Deleting Packs and Evidence ---------------------------------------------------------


EVIDENCE_DELETED = Removal("evidence_deleted", "Its Evidence was deleted from your Profile.")


def drop_queued_work(conn: Any, user_id: UUID, key: str, ids: list[Any]) -> None:
    """Queued work for records that are going, so a worker never writes them back."""
    conn.execute(
        "DELETE FROM jobs WHERE user_id = %s AND payload ->> %s = ANY(%s)",
        (user_id, key, [str(i) for i in ids]),
    )


def delete_packs(conn: Any, user_id: UUID, application_ids: list[Any]) -> None:
    """Delete every Pack version of these Applications, and any work queued for them."""
    packs = conn.execute(
        """DELETE FROM application_packs WHERE user_id = %s AND application_id = ANY(%s)
           RETURNING id""",
        (user_id, application_ids),
    ).fetchall()
    drop_queued_work(conn, user_id, "pack_id", [p["id"] for p in packs])


@router.delete("/api/applications/{application_id}/pack")
def delete_pack(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Delete every version of the Pack; the Application stays."""
    with connect() as conn:
        pack = latest_pack(conn, user_id, application_id)
        if pack["id"] is None:
            raise HTTPException(409, NO_PACK)
        if pack["submitted_at"] is not None:
            raise HTTPException(
                409,
                "A Submitted Application keeps the Pack you sent. "
                "Delete the Application to delete its Pack.",
            )
        delete_packs(conn, user_id, [application_id])
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/pack", status_code=202)
def write_new_pack(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Write a new Pack for an Application whose Pack was deleted."""
    with connect() as conn:
        if latest_pack(conn, user_id, application_id)["id"] is not None:
            raise HTTPException(409, "This Application already has an Application Pack.")
        pack: Any = conn.execute(
            """INSERT INTO application_packs (user_id, application_id, version)
               VALUES (%s, %s, %s) RETURNING id""",
            (user_id, application_id, next_version(conn, user_id, application_id)),
        ).fetchone()
        queue_pack(conn, user_id, pack["id"])
    return application_view(user_id, application_id)


def take_out_evidence(
    resume: Resume, letter: CoverLetter, evidence_id: int, text: str, submitted: bool
) -> tuple[bool, list[RemovedClaim]]:
    """Take a deleted Evidence item out of a Pack's Claims, changing them in place.

    A Submitted Pack keeps every Claim as it was sent, with that Evidence marked deleted.
    Otherwise a Claim that loses its only Evidence becomes a Removed Claim. Returns whether
    anything changed, and the Claims removed.
    """
    changed = False
    removed: list[RemovedClaim] = []

    def cites(ref: EvidenceRef) -> bool:
        # Packs made before IDs were kept are matched by the Evidence text.
        return ref.id == evidence_id if ref.id is not None else ref.text == text

    def still_supported(claim: Claim) -> bool:
        nonlocal changed
        gone = [ref for ref in claim.evidence if cites(ref)]
        if not gone:
            return True
        changed = True
        if submitted:
            for ref in gone:
                ref.deleted = True
            return True
        claim.evidence = [ref for ref in claim.evidence if not cites(ref)]
        if claim.evidence:
            return True
        removed.append(listed(claim.text, EVIDENCE_DELETED, claim.id))
        return False

    def kept(claims: list[Claim]) -> list[Claim]:
        return [c for c in claims if still_supported(c)]

    for section in resume.sections:
        roles: list[Role] = []
        for role in section.roles:
            if still_supported(role.heading):
                roles.append(Role(heading=role.heading, lines=kept(role.lines)))
            else:
                removed.extend(
                    listed(line.text, WITH_HEADING, line.id) for line in role.lines if not line.kept
                )
        groups, loose = regroup(
            [
                (g.heading if still_supported(g.heading) else None, kept(g.claims))
                for g in section.groups
            ],
            lambda heading: removed.append(listed(heading.text, EMPTY_GROUP, heading.id)),
        )
        section.claims, section.groups, section.roles = (
            [*kept(section.claims), *loose],
            groups,
            roles,
        )
    resume.sections = [section for section in resume.sections if section.filled()]
    letter.paragraphs = [p for p in map(kept, letter.paragraphs) if p]
    return changed, removed


def forget_evidence(conn: Any, user_id: UUID, evidence_id: int, text: str) -> None:
    """Change the Matches and Packs that relied on an Evidence item being deleted."""
    conn.execute(
        # Ratings made before Evidence IDs were kept are matched by the Evidence text.
        f"""UPDATE matches m SET profile_changed = true,
               profile_change = {change_with("deleted")}
           WHERE m.user_id = %s
             AND NOT EXISTS (SELECT 1 FROM applications a
                             WHERE a.job_posting_id = m.job_posting_id AND a.user_id = m.user_id)
             AND EXISTS (SELECT 1 FROM jsonb_array_elements(m.requirements) r
                         WHERE CASE WHEN jsonb_array_length(COALESCE(r -> 'evidence_ids', '[]'))
                                         > 0
                                    THEN r -> 'evidence_ids' @> %s
                                    ELSE r -> 'evidence' ? %s END)""",
        (user_id, Jsonb([evidence_id]), text),
    )
    packs = conn.execute(
        """SELECT pack.id, pack.resume, pack.cover_letter, pack.removed_claims,
                  a.submitted_at IS NOT NULL AS submitted
           FROM application_packs pack
           JOIN applications a ON a.id = pack.application_id AND a.user_id = pack.user_id
           WHERE pack.user_id = %s AND pack.status = 'ready'
           FOR UPDATE OF pack""",
        (user_id,),
    ).fetchall()
    for pack in packs:
        resume, letter = Resume(**pack["resume"]), CoverLetter(**pack["cover_letter"])
        changed, removed = take_out_evidence(resume, letter, evidence_id, text, pack["submitted"])
        if not changed:
            continue
        listing = [RemovedClaim(**r) for r in pack["removed_claims"]]
        # A kept line that left with its job heading isn't kept any more.
        unkeep_absent(listing, placed_ids(resume, letter))
        conn.execute(
            # Changed documents need reviewing again; a Submitted Pack's review stays.
            """UPDATE application_packs SET resume = %s, cover_letter = %s,
                   removed_claims = %s,
                   reviewed_at = CASE WHEN %s THEN reviewed_at END
               WHERE id = %s AND user_id = %s""",
            (
                Jsonb(resume.model_dump()),
                Jsonb(letter.model_dump()),
                Jsonb([r.model_dump() for r in listing + removed]),
                pack["submitted"],
                pack["id"],
                user_id,
            ),
        )
