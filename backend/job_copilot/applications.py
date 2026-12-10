"""Applications over HTTP: Apply, the Application screen, review and Submitted, and Outcomes.

Apply never submits anything. The Pack is written in pack_writing, and every change to its
versions goes through pack_versions; documents are saved only after Verification, so an
unverified Pack can't be shown.
"""

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from job_copilot import gateway, pack_versions
from job_copilot.coverage import Coverage, keyword_coverage
from job_copilot.db import UserId, connect
from job_copilot.eval_runs import EvalStatus, eval_status
from job_copilot.pack_contents import (
    DraftClaim,
    DraftSection,
    ListedClaim,
    PackState,
)
from job_copilot.pack_versions import (
    APPLICATION_GONE,
    LATEST_PACK,
    UNOPENED_PACK_DELETES_ON,
    claim_to_check_again,
    latest_pack,
    listed_claims,
    record_keep_anyway,
    settle_check_again,
)
from job_copilot.pack_writing import (
    pack_evidence,
    verify,
)

# isort: off
# Re-exported for the tests that build documents, or name a Claim's kind, through here.
from job_copilot.pack_writing import (
    claim_kind as claim_kind,
)
from job_copilot.pack_contents import (
    Claim as Claim,
    CoverLetter as CoverLetter,
    EvidenceRef as EvidenceRef,
    Group as Group,
    Resume as Resume,
    Role as Role,
    Section as Section,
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


# What Application `a` has cost so far.
COST = """(SELECT COALESCE(sum(c.cost_usd), 0) FROM model_calls c
           WHERE c.application_id = a.id AND c.user_id = a.user_id)"""


def _cited_ids(resume: Resume) -> set[int]:
    return {ref.id for claim in resume.all_claims() for ref in claim.evidence if ref.id is not None}


def application_view(user_id: UUID, application_id: UUID) -> ApplicationView:
    with connect() as conn:
        views = application_views(conn, user_id, application_id)
    if not views:
        raise HTTPException(404, APPLICATION_GONE)
    return views[0]


def application_views(
    conn: Any, user_id: UUID, application_id: UUID | None = None
) -> list[ApplicationView]:
    """The person's Applications as they're shown, oldest first; or just one. Read in one
    query, so Export doesn't read each Application on its own."""
    only_one = "AND a.id = %s" if application_id else ""
    rows: Any = conn.execute(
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
                WHERE a.user_id = %s {only_one}
                ORDER BY a.created_at""",
        (user_id, application_id) if application_id else (user_id,),
    ).fetchall()
    if not rows:
        return []
    evals = eval_status(conn, user_id)
    return [_view(row, evals) for row in rows]


def _view(row: Any, evals: EvalStatus) -> ApplicationView:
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
            pack_versions.start(conn, user_id, application_id, first=True)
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
    pack_versions.retry(user_id, application_id)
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
        pack_versions.request_changes(conn, user_id, application_id, change.request)
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/previous")
def previous_version(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Go back to the version before the latest; the one restored needs reviewing again."""
    with connect() as conn:
        pack_versions.go_back(conn, user_id, application_id)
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


@router.put("/api/applications/{application_id}/review")
def review_pack(application_id: UUID, review: Review, user_id: UserId) -> ApplicationView:
    """The tick that unlocks downloads and "I submitted it"."""
    with connect() as conn:
        pack_versions.set_reviewed(conn, user_id, application_id, review.reviewed)
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/submitted")
def mark_submitted(application_id: UUID, user_id: UserId) -> ApplicationView:
    """The person says they submitted it themselves; nothing here ever submits."""
    with connect() as conn:
        sent = pack_versions.settle_submitted(conn, user_id, application_id)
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


# --- Deleting a Pack, and writing a new one ----------------------------------------------


@router.delete("/api/applications/{application_id}/pack")
def delete_pack(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Delete every version of the Pack; the Application stays."""
    with connect() as conn:
        pack_versions.delete_pack(conn, user_id, application_id)
    return application_view(user_id, application_id)


@router.post("/api/applications/{application_id}/pack", status_code=202)
def write_new_pack(application_id: UUID, user_id: UserId) -> ApplicationView:
    """Write a new Pack for an Application whose Pack was deleted."""
    with connect() as conn:
        pack_versions.start_new_pack(conn, user_id, application_id)
    return application_view(user_id, application_id)
