"""The one place that turns evidence changes into their effects: Confirmed Evidence added, or
any Evidence deleted. It alone marks Matches "Profile changed", and takes deleted Evidence out
of Application Packs; a new rating clears the label with CLEARED."""

import re
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from job_copilot.pack_versions import placed_ids, unkeep_absent
from job_copilot.pack_writing import (
    EMPTY_GROUP,
    WITH_HEADING,
    Claim,
    CoverLetter,
    EvidenceRef,
    Removal,
    RemovedClaim,
    Resume,
    Role,
    listed,
    regroup,
)

# What a new rating sets: a Match rated against the current Evidence has nothing changed.
CLEARED = "profile_changed = false, profile_change = NULL"

EVIDENCE_DELETED = Removal("evidence_deleted", "Its Evidence was deleted from your Profile.")


# Words too common in Evidence and Requirements to say a new item covers anything.
COMMON_WORDS = frozenset(
    """a an and are as at be by for from has have in into is it of on or our the their to was
    we were with you your using used use work worked working experience years year strong good
    skills skill knowledge ability able team teams project projects github language topics
    last updated jan feb mar apr may jun jul aug sep oct nov dec plus etc including new
    development developing developer software data system systems engineering engineer design
    designing management services service solutions solution tools tool platform platforms
    building build built production modern based""".split()
)
# Languages named by one letter still count.
ONE_LETTER_LANGUAGES = frozenset({"c", "r"})


def _telling_words(text: str) -> set[str]:
    """The words that say what a piece of Evidence or a Requirement is about."""
    words = {word.strip(".") for word in re.findall(r"[a-z0-9+#.]+", text.casefold())}
    return {
        w
        for w in words
        if (len(w) > 1 or w in ONE_LETTER_LANGUAGES) and not w.isdigit() and w not in COMMON_WORDS
    }


ProfileChange = Literal["added", "deleted", "both"]


def _change_with(change: Literal["added", "deleted"]) -> str:
    """SQL for a Match's profile_change once this change is added to it."""
    # A Match marked before what changed was recorded stays unsaid rather than guessed.
    return f"""CASE WHEN m.profile_change IS NULL AND m.profile_changed THEN NULL
                     WHEN m.profile_change IS NULL OR m.profile_change = '{change}'
                     THEN '{change}' ELSE 'both' END"""


def added(conn: Any, user_id: UUID, texts: list[str]) -> None:
    """Mark unapplied Matches "Profile changed" when newly Confirmed Evidence may cover one of
    their unmet Requirements, so the person knows which are worth a Rescore."""
    # ponytail: shared words only, no model. A Requirement worded differently isn't marked
    # ("Node" vs "node.js"), and a shared word that means little marks one it shouldn't; it's
    # only a label. Ask a model per Match if either happens too often.
    new = set().union(*map(_telling_words, texts)) if texts else set()
    if not new:
        return
    matches = conn.execute(
        """SELECT m.job_posting_id, m.requirements FROM matches m
           WHERE m.user_id = %s
             AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.user_id = m.user_id
                             AND a.job_posting_id = m.job_posting_id)""",
        (user_id,),
    ).fetchall()
    affected = [
        m["job_posting_id"]
        for m in matches
        if any(
            r.get("result") in ("missing", "partial")
            and _telling_words(r.get("requirement", "")) & new
            for r in m["requirements"]
        )
    ]
    if affected:
        conn.execute(
            f"""UPDATE matches m SET profile_changed = true,
                   profile_change = {_change_with("added")}
               WHERE m.user_id = %s AND m.job_posting_id = ANY(%s)""",
            (user_id, affected),
        )


def take_out(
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


def deleted(conn: Any, user_id: UUID, evidence_id: int, text: str) -> None:
    """Change the Matches and Packs that relied on an Evidence item being deleted."""
    conn.execute(
        # Ratings made before Evidence IDs were kept are matched by the Evidence text.
        f"""UPDATE matches m SET profile_changed = true,
               profile_change = {_change_with("deleted")}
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
        changed, removed = take_out(resume, letter, evidence_id, text, pack["submitted"])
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
