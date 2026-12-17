"""Pack versions and Claim decisions: each version's lifecycle, from starting it with its writing
queued to deleting it, and Keep Anyway, Check again and carrying kept Claims forward. It alone
writes Application Packs, so the status rules live here; the routes in applications.py only
map HTTP to it."""

from datetime import UTC, datetime
from typing import Any, Literal, NamedTuple
from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from job_copilot import jobs
from job_copilot.db import connect
from job_copilot.evidence_snapshot import EvidenceSnapshot
from job_copilot.pack_contents import (
    EMPTY_GROUP,
    EVIDENCE_DELETED,
    TOO_LONG,
    UNCHECKED,
    Claim,
    CoverLetter,
    DraftClaim,
    ListedClaim,
    PackState,
    RemovedClaim,
    Resume,
    assemble,
    listed,
    resume_drafts,
)
from job_copilot.profile import DEFAULT_ACCENT, for_model

NOT_READY = "This Application Pack isn't ready yet. Wait for it to finish, then reload the page."
NO_PACK = "This Application has no Application Pack. Reload the page to see it as it is now."


APPLICATION_GONE = "This Application no longer exists. Go back to Your Job Postings."

# The newest Pack version of Application `a`.
LATEST_PACK = """(SELECT latest.id FROM application_packs latest
                  WHERE latest.application_id = a.id AND latest.user_id = a.user_id
                  ORDER BY version DESC LIMIT 1)"""


def latest_pack(conn: Any, user_id: UUID, application_id: UUID) -> Any:
    """The newest Pack of the person's Application, with the Application locked for change.

    It comes with what the files and the Application's steps need: the posting's title and
    employer, when it was Submitted, and the person's name and contact line. Its Pack fields
    are None when the Application has no Pack; there's a 404 when there is no Application.
    """
    pack = conn.execute(
        f"""SELECT pack.*, a.submitted_at, p.title, p.employer, pr.name, pr.contact,
                   COALESCE(pr.accent_colour, %s) AS accent_colour
            FROM applications a
            LEFT JOIN application_packs pack ON pack.id = {LATEST_PACK} AND pack.user_id = a.user_id
            JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
            LEFT JOIN profiles pr ON pr.user_id = a.user_id
            WHERE a.id = %s AND a.user_id = %s
            FOR UPDATE OF a""",
        (DEFAULT_ACCENT, application_id, user_id),
    ).fetchone()
    if pack is None:
        raise HTTPException(404, APPLICATION_GONE)
    return pack


# --- Claims without Evidence -------------------------------------------------------------

UNSAVED_DRAFT = "This Pack was written before Claims could be kept. Write a new Pack to keep it."
NOT_KEPT = "This Claim isn't kept. Reload the page to see the Pack as it is now."
SUBMITTED_NEXT_STEP = "You can still download its files and record its Outcome."
KEEPS_SUBMITTED = "A Submitted Application keeps the Pack you submitted."
KEEPS_SUBMITTED_PACK = f"{KEEPS_SUBMITTED} {SUBMITTED_NEXT_STEP}"
NOT_LISTED = "This Claim is no longer listed. Refresh the page to see the Pack as it is now."
PACK_CHANGED = "This Application Pack changed meanwhile. Look again, then try again."


def all_claims(resume: Resume, letter: CoverLetter) -> list[Claim]:
    """Every Claim in a Pack's documents, the resume's first."""
    return [*resume.all_claims(), *(c for paragraph in letter.paragraphs for c in paragraph)]


def placed_ids(resume: Resume, letter: CoverLetter) -> set[str]:
    """The IDs of the Claims placed in the documents."""
    return {c.id for c in all_claims(resume, letter) if c.id}


class SavedPack(NamedTuple):
    """A ready Pack's documents, Removed Claims and draft, as saved."""

    resume: Resume
    letter: CoverLetter
    removed: list[RemovedClaim]
    # None for Packs written before drafts were saved.
    draft: dict[str, Any] | None

    @classmethod
    def of(cls, row: Any) -> "SavedPack":
        return cls(
            Resume(**row["resume"]),
            CoverLetter(**row["cover_letter"]),
            [RemovedClaim(**r) for r in row["removed_claims"]],
            row["draft"],
        )

    def placed(self) -> set[str]:
        """The draft IDs of the Claims in the documents."""
        return placed_ids(self.resume, self.letter)

    def present(self) -> dict[str, Claim]:
        """The Claims the documents should hold, by draft ID: verified ones and kept ones."""
        found = {c.id: c for c in all_claims(self.resume, self.letter) if c.id and not c.kept}
        return found | {
            r.id: Claim(text=r.text, evidence=[], id=r.id, kept=True)
            for r in self.removed
            if r.kept and r.id
        }

    def cant_keep(self, entry: RemovedClaim) -> str | None:
        """Why Keep Anyway isn't offered for this Removed Claim, or None when it is."""
        if self.draft is None or entry.id is None:
            return UNSAVED_DRAFT
        if entry.kind == "evidence_deleted":
            return "You deleted its Evidence. Add Evidence for it again, then Check again."
        if entry.reason == TOO_LONG.reason:
            return "It's too long to keep. Leave it out, or add a shorter version to your Profile."
        if entry.reason == EMPTY_GROUP.reason:
            return (
                "None of the skills under this heading are in the Pack, so it has nothing to head."
            )
        heading = _heading_of(self.draft, entry.id)
        if heading and heading not in self.present():
            return "Keep its job heading, or bring it back, first."
        return None

    def can_check(self, entry: RemovedClaim) -> bool:
        """Whether Check again could bring it back, once the person has added Evidence."""
        cant = self.cant_keep(entry)
        return not entry.kept and (cant is None or entry.kind == "evidence_deleted")

    def entry(self, claim_id: str) -> int:
        """Where a Removed Claim is listed, by its draft ID."""
        for index, entry in enumerate(self.removed):
            if entry.id == claim_id:
                return index
        raise HTTPException(409, NOT_LISTED)


def _heading_of(draft: dict[str, Any], claim_id: str) -> str | None:
    """The draft ID of the job heading over a role's line, if it is one."""
    for section in draft["resume"]:
        for role in section["roles"]:
            if any(line["id"] == claim_id for line in role["lines"]):
                heading: str = role["heading"]["id"]
                return heading
    return None


def _placed(draft: dict[str, Any], present: dict[str, Claim]) -> tuple[Resume, CoverLetter]:
    """The documents again from the Pack's draft, with each Claim present in its place."""
    return assemble(
        draft["resume"],
        draft["cover_letter"],
        lambda d, forced_removal: None if forced_removal else present.get(d["id"]),
        lambda heading: None,
    )


def listed_claims(row: Any) -> list[ListedClaim]:
    saved = SavedPack.of(row)
    placed = saved.placed()
    return [
        ListedClaim(
            **r.model_dump(exclude={"kept"}),
            kept=r.kept and r.id in placed,
            cant_keep=None if r.kept else saved.cant_keep(r),
            can_check=saved.can_check(r),
        )
        for r in saved.removed
    ]


def changeable(conn: Any, user_id: UUID, application_id: UUID) -> Any:
    """The latest Pack, locked, when its Claims can still change: ready and not Submitted."""
    pack = latest_pack(conn, user_id, application_id)
    check_ready(pack)
    if pack["submitted_at"] is not None:
        raise HTTPException(409, KEEPS_SUBMITTED_PACK)
    return pack


def unkeep_absent(removed: list[RemovedClaim], placed: set[str]) -> list[str]:
    """Stop keeping Claims no longer in the documents, as a line whose job heading went, and
    return their draft IDs."""
    gone = [r for r in removed if r.kept and r.id not in placed]
    for r in gone:
        r.kept = False
    return [r.id for r in gone if r.id]


def _record(
    conn: Any,
    user_id: UUID,
    application_id: UUID,
    version: int,
    claim_ids: list[str],
    kept: bool,
) -> None:
    for claim_id in claim_ids:
        conn.execute(
            """INSERT INTO keep_decisions (user_id, application_id, version, claim_id, kept)
               VALUES (%s, %s, %s, %s, %s)""",
            (user_id, application_id, version, claim_id, kept),
        )


def _save_placed(
    conn: Any, user_id: UUID, pack: Any, present: dict[str, Claim], removed: list[RemovedClaim]
) -> list[str]:
    """Place the documents again and save them; changed documents need reviewing again.

    Returns the draft IDs of kept Claims that left with their job heading.
    """
    resume, letter = _placed(pack["draft"], present)
    gone = unkeep_absent(removed, placed_ids(resume, letter))
    rewrite(conn, user_id, pack["id"], resume, letter, removed)
    return gone


def _comparable(text: str) -> str:
    return " ".join(text.casefold().split())


def _carry_kept(
    saved: SavedPack, earlier: list[RemovedClaim]
) -> tuple[Resume, CoverLetter, list[str]]:
    """Keep again what the previous version kept, where this draft still has the same Claim and
    Verification removed it again. Returns the documents and the draft IDs carried over."""
    wanted = {_comparable(r.text) for r in earlier}
    carried: list[str] = []
    for entry in saved.removed:
        if entry.id and _comparable(entry.text) in wanted and saved.cant_keep(entry) is None:
            entry.kept = True
            carried.append(entry.id)
    if not carried or saved.draft is None:
        return saved.resume, saved.letter, []
    resume, letter = _placed(saved.draft, saved.present())
    return resume, letter, carried


def version_before(conn: Any, user_id: UUID, application_id: UUID, version: int) -> Any:
    """The Pack version just before this one, if there is one."""
    return conn.execute(
        """SELECT id, removed_claims FROM application_packs
           WHERE application_id = %s AND user_id = %s AND version < %s
           ORDER BY version DESC LIMIT 1""",
        (application_id, user_id, version),
    ).fetchone()


def next_version(conn: Any, user_id: UUID, application_id: UUID) -> int:
    """The number for a new Pack version: one never used before for this Application."""
    row: Any = conn.execute(
        """UPDATE applications SET versions_written = versions_written + 1
           WHERE id = %s AND user_id = %s RETURNING versions_written""",
        (application_id, user_id),
    ).fetchone()
    version: int = row["versions_written"]
    return version


def _draft_claim(draft: dict[str, Any], claim_id: str) -> tuple[DraftClaim, bool]:
    """A Claim in the draft, and whether it's in the cover letter."""
    for found in (d for paragraph in draft["cover_letter"] for d in paragraph):
        if found["id"] == claim_id:
            return found, True
    for found in resume_drafts(draft["resume"]):
        if found["id"] == claim_id:
            return found, False
    raise HTTPException(409, NOT_LISTED)


def check_ready(pack: Any) -> None:
    if pack["id"] is None:
        raise HTTPException(409, NO_PACK)
    if pack["status"] != "ready":
        raise HTTPException(409, NOT_READY)


def record_keep_anyway(
    conn: Any, user_id: UUID, application_id: UUID, claim_id: str, kept: bool
) -> None:
    """Record a Keep Anyway decision, or undoing one, and place the documents again."""
    pack = changeable(conn, user_id, application_id)
    saved = SavedPack.of(pack)
    entry = saved.removed[saved.entry(claim_id)]
    if kept and not entry.kept:
        cant = saved.cant_keep(entry)
        if cant:
            raise HTTPException(409, cant)
    if not kept and not entry.kept:
        raise HTTPException(409, NOT_KEPT)
    if entry.kept != kept:
        entry.kept = kept
        gone = _save_placed(conn, user_id, pack, saved.present(), saved.removed)
        _record(conn, user_id, application_id, pack["version"], [claim_id], kept)
        # Lines kept under a job heading that's no longer kept go with it.
        _record(conn, user_id, application_id, pack["version"], gone, False)


def carry_kept_forward(
    conn: Any, user_id: UUID, application_id: UUID, version: int, saved: SavedPack
) -> tuple[Resume, CoverLetter]:
    """A new version keeps the Claims the person kept in the version before it."""
    earlier = version_before(conn, user_id, application_id, version)
    if not earlier:
        return saved.resume, saved.letter
    kept = [RemovedClaim(**r) for r in earlier["removed_claims"] or [] if r.get("kept")]
    resume, letter, carried = _carry_kept(saved, kept)
    _record(conn, user_id, application_id, version, carried, True)
    return resume, letter


def claim_to_check_again(
    conn: Any, user_id: UUID, application_id: UUID, claim_id: str
) -> tuple[UUID, DraftClaim, bool]:
    """The latest Pack's id, and a Removed Claim as drafted, if it can be checked again."""
    pack = changeable(conn, user_id, application_id)
    saved = SavedPack.of(pack)
    entry = saved.removed[saved.entry(claim_id)]
    if not saved.can_check(entry):
        raise HTTPException(409, saved.cant_keep(entry) or NOT_KEPT)
    assert saved.draft is not None
    drafted, in_letter = _draft_claim(saved.draft, claim_id)
    return pack["id"], drafted, in_letter


def settle_check_again(
    conn: Any,
    user_id: UUID,
    application_id: UUID,
    pack_id: UUID,
    claim: Claim,
    result: PackState,
    evidence: EvidenceSnapshot,
) -> None:
    """Bring a checked Claim back with its Evidence, or bring its reason up to date. Evidence
    that went during the check doesn't count for it: with none left, it stays removed."""
    assert claim.id is not None
    # Read first: it locks the Evidence before the Pack, in the order a deletion takes them.
    gone = {item.id for item in evidence.gone_since(conn)}
    latest = changeable(conn, user_id, application_id)
    if latest["id"] != pack_id:
        raise HTTPException(409, PACK_CHANGED)
    now = SavedPack.of(latest)
    index = now.entry(claim.id)
    supported = result["supported"].get(claim.id)
    removal = result["removed"].get(claim.id, UNCHECKED)
    # Evidence that went is dropped, as evidence_changes._drop_evidence takes deleted Evidence
    # out of a Pack: a Claim left with none stays removed, because its Evidence was deleted.
    cited = [evidence.ref(n) for n in supported or []]
    refs = [ref for ref in cited if ref.id not in gone]
    if cited and not refs:
        supported, removal = None, EVIDENCE_DELETED
    if supported is None:
        now.removed[index] = listed(now.removed[index].text, removal, claim.id)
        conn.execute(
            "UPDATE application_packs SET removed_claims = %s WHERE id = %s AND user_id = %s",
            (Jsonb([r.model_dump() for r in now.removed]), latest["id"], user_id),
        )
    else:
        now.removed.pop(index)
        present = now.present()
        present[claim.id] = claim.model_copy(update={"evidence": refs})
        _save_placed(conn, user_id, latest, present, now.removed)


# --- The lifecycle -----------------------------------------------------------------------
# Every write to Application Packs is here, so a Pack version's status rules live in one place:
# started with its writing queued, written or waiting, gone back from, reviewed, and deleted.

# A Pack never submitted is deleted this long after its Application was last opened.
UNOPENED_PACK_DAYS = 90
# When Application `a`'s never-submitted Pack is deleted.
UNOPENED_PACK_DELETES_ON = f"(a.opened_at + interval '{UNOPENED_PACK_DAYS} days')::date"
# Pack versions other than the one sent, once an Application is Submitted.
OTHER_VERSIONS_DAYS = 30
OTHER_VERSIONS_DELETES_ON = f"(a.submitted_at + interval '{OTHER_VERSIONS_DAYS} days')::date"

# Each version is written with every request so far, so the list stays short.
MAX_CHANGE_REQUESTS = 5
PACK_NOT_WAITING = "This Application Pack isn't waiting. Reload the page to see it as it is now."

Failure = Literal["model_unavailable", "unusable_answer"]


def _queue(conn: Any, user_id: UUID, pack_id: int, *, retry: bool = False) -> None:
    """Queue writing a Pack, as a Retry starting its paused steps at once. With no Confirmed
    Evidence, refuse: raising rolls back the caller."""
    if not conn.execute(
        "SELECT 1 FROM evidence WHERE user_id = %s AND confirmed LIMIT 1", (user_id,)
    ).fetchone():
        raise HTTPException(
            409,
            "Nothing was started: an Application Pack is written only from Confirmed Evidence. "
            "Add Evidence on your Profile, or confirm what's there, then try again.",
        )
    if retry:
        jobs.retry(conn, user_id, "generate_pack", {"pack_id": pack_id})
    else:
        jobs.queue(conn, user_id, "generate_pack", {"pack_id": pack_id})


def start(
    conn: Any,
    user_id: UUID,
    application_id: UUID,
    change_requests: list[str] | None = None,
    first: bool = False,
) -> None:
    """Start a Pack version and queue its writing. A new Application's first is version 1, which
    its count of versions written already holds; any later one takes the next number."""
    pack: Any = conn.execute(
        """INSERT INTO application_packs (user_id, application_id, version, change_requests)
           VALUES (%s, %s, %s, %s) RETURNING id""",
        (
            user_id,
            application_id,
            1 if first else next_version(conn, user_id, application_id),
            Jsonb(change_requests or []),
        ),
    ).fetchone()
    _queue(conn, user_id, pack["id"])


def request_changes(conn: Any, user_id: UUID, application_id: UUID, request: str) -> None:
    """Start a version written with this Change Request and every earlier one."""
    pack = changeable(conn, user_id, application_id)
    asked = [
        *pack["change_requests"],
        for_model(request, pack["name"], pack["contact"], whole_document=False),
    ]
    if len(asked) > MAX_CHANGE_REQUESTS:
        raise HTTPException(
            409,
            f"This Pack has had {MAX_CHANGE_REQUESTS} Change Requests, the most it takes. Go "
            "back to an earlier version, or delete the Pack and write a new one.",
        )
    start(conn, user_id, application_id, asked)


def start_new_pack(conn: Any, user_id: UUID, application_id: UUID) -> None:
    """Start a new Pack for an Application whose Pack was deleted."""
    if latest_pack(conn, user_id, application_id)["id"] is not None:
        raise HTTPException(
            409, "This Application already has an Application Pack. Reload the page to see it."
        )
    start(conn, user_id, application_id)


def still_writing(conn: Any, user_id: UUID, pack_id: int) -> bool:
    """Lock a version being written; False when Back to previous version deleted it meanwhile."""
    return bool(
        conn.execute(
            """SELECT 1 FROM application_packs
               WHERE id = %s AND user_id = %s AND status = 'generating' FOR UPDATE""",
            (pack_id, user_id),
        ).fetchone()
    )


def settle_written(
    conn: Any,
    user_id: UUID,
    pack_id: int,
    application_id: UUID,
    version: int,
    written: SavedPack,
    model: str,
) -> None:
    """Save a written version as ready, keeping again what the version before kept."""
    resume, letter = carry_kept_forward(conn, user_id, application_id, version, written)
    conn.execute(
        """UPDATE application_packs SET status = 'ready', resume = %s, cover_letter = %s,
               removed_claims = %s, model = %s, draft = %s
           WHERE id = %s AND user_id = %s""",
        (
            Jsonb(resume.model_dump()),
            Jsonb(letter.model_dump()),
            Jsonb([r.model_dump() for r in written.removed]),
            model,
            Jsonb(written.draft),
            pack_id,
            user_id,
        ),
    )


def settle_waiting(conn: Any, user_id: UUID, pack_id: int, failure: Failure | None) -> None:
    """A version that couldn't be written waits for Retry, with why if it's known."""
    conn.execute(
        """UPDATE application_packs SET status = 'waiting', failure = %s
           WHERE id = %s AND user_id = %s AND status = 'generating'""",
        (failure, pack_id, user_id),
    )


def retry(user_id: UUID, application_id: UUID) -> None:
    """Write a waiting version again."""
    with connect() as conn:
        latest = latest_pack(conn, user_id, application_id)
        if latest["status"] != "waiting":
            raise HTTPException(409, PACK_NOT_WAITING)
        conn.execute(
            """UPDATE application_packs SET status = 'generating', failure = NULL
               WHERE id = %s AND user_id = %s""",
            (latest["id"], user_id),
        )
        _queue(conn, user_id, latest["id"], retry=True)


def go_back(conn: Any, user_id: UUID, application_id: UUID) -> None:
    """Go back to the version before the latest, deleting the latest, even one still being
    written. The version restored needs reviewing again."""
    pack = latest_pack(conn, user_id, application_id)
    if pack["id"] is None:
        raise HTTPException(409, NO_PACK)
    if pack["submitted_at"] is not None:
        raise HTTPException(409, KEEPS_SUBMITTED_PACK)
    earlier = version_before(conn, user_id, application_id, pack["version"])
    if earlier is None:
        raise HTTPException(
            409,
            "This is the Pack's first version, so there's none before it. To start again, "
            "delete this Pack and write a new one.",
        )
    conn.execute(
        "DELETE FROM application_packs WHERE id = %s AND user_id = %s", (pack["id"], user_id)
    )
    jobs.drop_for(conn, user_id, "pack_id", [pack["id"]])
    conn.execute(
        "UPDATE application_packs SET reviewed_at = NULL WHERE id = %s AND user_id = %s",
        (earlier["id"], user_id),
    )


def set_reviewed(conn: Any, user_id: UUID, application_id: UUID, reviewed: bool) -> None:
    """The tick that unlocks downloads and "I submitted it"."""
    pack = latest_pack(conn, user_id, application_id)
    check_ready(pack)
    if pack["submitted_at"] is not None:
        raise HTTPException(
            409, f"This Application is Submitted, so its review stays. {SUBMITTED_NEXT_STEP}"
        )
    conn.execute(
        "UPDATE application_packs SET reviewed_at = %s WHERE id = %s AND user_id = %s",
        (datetime.now(UTC) if reviewed else None, pack["id"], user_id),
    )


def rewrite(
    conn: Any,
    user_id: UUID,
    pack_id: int,
    resume: Resume,
    letter: CoverLetter,
    removed: list[RemovedClaim],
    review_stays: bool = False,
) -> None:
    """Save a version's changed documents. They need reviewing again, unless the review stays,
    as a Submitted Pack's does."""
    conn.execute(
        """UPDATE application_packs SET resume = %s, cover_letter = %s, removed_claims = %s,
               reviewed_at = CASE WHEN %s THEN reviewed_at END
           WHERE id = %s AND user_id = %s""",
        (
            Jsonb(resume.model_dump()),
            Jsonb(letter.model_dump()),
            Jsonb([r.model_dump() for r in removed]),
            review_stays,
            pack_id,
            user_id,
        ),
    )


NOT_REVIEWED = "Tick “I've reviewed this Application Pack” first."


def check_reviewed(pack: Any) -> None:
    """Downloads and "I submitted it" stay locked until the verified Pack is reviewed."""
    check_ready(pack)
    if pack["reviewed_at"] is None:
        raise HTTPException(409, NOT_REVIEWED)


def settle_submitted(conn: Any, user_id: UUID, application_id: UUID) -> int | None:
    """The version Submitted, when the person marks the Application Submitted. A ready Pack must be
    reviewed first. With none ready, they applied with their own resume: any version still
    being written, or waiting, is dropped, so none appears later."""
    pack = latest_pack(conn, user_id, application_id)
    if pack["status"] == "ready":
        check_reviewed(pack)
        sent: int = pack["id"]
        return sent
    if pack["submitted_at"] is None:
        delete_versions(conn, user_id, [application_id])
    return None


def delete_versions(conn: Any, user_id: UUID, application_ids: list[Any]) -> None:
    """Delete every Pack version of these Applications, and any work queued for them."""
    packs = conn.execute(
        """DELETE FROM application_packs WHERE user_id = %s AND application_id = ANY(%s)
           RETURNING id""",
        (user_id, application_ids),
    ).fetchall()
    jobs.drop_for(conn, user_id, "pack_id", [p["id"] for p in packs])


def delete_pack(conn: Any, user_id: UUID, application_id: UUID) -> None:
    """Delete every version of the Pack; the Application stays."""
    pack = latest_pack(conn, user_id, application_id)
    if pack["id"] is None:
        raise HTTPException(409, NO_PACK)
    if pack["submitted_at"] is not None:
        raise HTTPException(
            409,
            f"{KEEPS_SUBMITTED} Delete the Application to delete its Pack.",
        )
    delete_versions(conn, user_id, [application_id])


def delete_due(conn: Any, user_id: UUID) -> None:
    """Delete what's past its time: never-submitted Packs left unopened, and the versions of a
    Submitted Application other than the one sent."""
    unopened = conn.execute(
        f"""SELECT a.id FROM applications a
            WHERE a.user_id = %s AND a.submitted_at IS NULL
              AND {UNOPENED_PACK_DELETES_ON} <= current_date""",
        (user_id,),
    ).fetchall()
    delete_versions(conn, user_id, [a["id"] for a in unopened])
    unsent_versions = conn.execute(
        f"""DELETE FROM application_packs pack USING applications a
            WHERE pack.application_id = a.id AND pack.user_id = a.user_id AND a.user_id = %s
              AND {OTHER_VERSIONS_DELETES_ON} <= current_date
              AND pack.id IS DISTINCT FROM a.submitted_pack_id
            RETURNING pack.id""",
        (user_id,),
    ).fetchall()
    jobs.drop_for(conn, user_id, "pack_id", [p["id"] for p in unsent_versions])
