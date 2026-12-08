"""Pack versions and Claim decisions: the latest version, saving a version, Keep Anyway and
Check again, carrying kept Claims forward, and finding the version before or after one."""

from typing import Any, NamedTuple
from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from job_copilot.pack_writing import (
    EMPTY_GROUP,
    TOO_LONG,
    UNCHECKED,
    Claim,
    CoverLetter,
    DraftClaim,
    EvidenceRef,
    ListedClaim,
    PackState,
    RemovedClaim,
    Resume,
    assemble,
    listed,
    resume_drafts,
)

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
                   COALESCE(pr.accent_colour, 'navy') AS accent_colour
            FROM applications a
            LEFT JOIN application_packs pack ON pack.id = {LATEST_PACK} AND pack.user_id = a.user_id
            JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
            LEFT JOIN profiles pr ON pr.user_id = a.user_id
            WHERE a.id = %s AND a.user_id = %s
            FOR UPDATE OF a""",
        (application_id, user_id),
    ).fetchone()
    if pack is None:
        raise HTTPException(404, APPLICATION_GONE)
    return pack


# --- Claims without Evidence -------------------------------------------------------------

UNSAVED_DRAFT = "This Pack was written before Claims could be kept. Write a new Pack to keep it."
NOT_KEPT = "This Claim isn't kept. Reload the page to see the Pack as it is now."
KEEPS_SENT_PACK = "A Submitted Application keeps the Pack you sent."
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
        raise HTTPException(409, KEEPS_SENT_PACK)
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
    conn.execute(
        """UPDATE application_packs SET resume = %s, cover_letter = %s, removed_claims = %s,
               reviewed_at = NULL
           WHERE id = %s AND user_id = %s""",
        (
            Jsonb(resume.model_dump()),
            Jsonb(letter.model_dump()),
            Jsonb([r.model_dump() for r in removed]),
            pack["id"],
            user_id,
        ),
    )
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
    evidence: dict[int, Any],
) -> None:
    """Bring a checked Claim back with its Evidence, or bring its reason up to date."""
    assert claim.id is not None
    latest = changeable(conn, user_id, application_id)
    if latest["id"] != pack_id:
        raise HTTPException(409, PACK_CHANGED)
    now = SavedPack.of(latest)
    index = now.entry(claim.id)
    supported = result["supported"].get(claim.id)
    if supported is None:
        removal = result["removed"].get(claim.id, UNCHECKED)
        now.removed[index] = listed(now.removed[index].text, removal, claim.id)
        conn.execute(
            "UPDATE application_packs SET removed_claims = %s WHERE id = %s AND user_id = %s",
            (Jsonb([r.model_dump() for r in now.removed]), latest["id"], user_id),
        )
    else:
        now.removed.pop(index)
        present = now.present()
        refs = [EvidenceRef.model_validate(evidence[n]) for n in supported]
        present[claim.id] = claim.model_copy(update={"evidence": refs})
        _save_placed(conn, user_id, latest, present, now.removed)
