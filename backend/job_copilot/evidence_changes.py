"""The one place that turns evidence changes into their effects: Confirmed Evidence added, or
any Evidence deleted. It alone marks Matches "Profile changed", and takes deleted Evidence out
of Application Packs and Form answers; a new rating clears the label, unless its Evidence
went while it ran (rated)."""

import re
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from job_copilot import pack_versions
from job_copilot.applied import has_application
from job_copilot.pack_contents import (
    EMPTY_GROUP,
    WITH_HEADING,
    Claim,
    CoverLetter,
    EvidenceRef,
    Removal,
    Removed,
    RemovedClaim,
    Resume,
    Role,
    listed,
    regroup,
)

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


def rated(conn: Any, user_id: UUID, posting_id: Any, gone: bool) -> None:
    """Label a Match just rated, in the transaction that saved it: Profile changed is cleared, as
    it was rated against the Evidence now, unless Evidence it was given went while it ran. Then
    it says Evidence was deleted, until the person rates it again."""
    conn.execute(
        """UPDATE matches SET profile_changed = %s, profile_change = %s
           WHERE job_posting_id = %s AND user_id = %s""",
        (gone, "deleted" if gone else None, posting_id, user_id),
    )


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
        f"""SELECT m.job_posting_id, m.requirements FROM matches m
           WHERE m.user_id = %s AND NOT {has_application("m.job_posting_id", "m.user_id")}""",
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


def _drop_evidence(claim: Claim, evidence_id: int, text: str, submitted: bool) -> tuple[bool, bool]:
    """Take a deleted Evidence item out of one Claim, in place: whether the Claim changed, and
    whether it's still supported.

    A Submitted Claim stays as it was sent, with that Evidence marked deleted. Otherwise the
    Evidence goes, and a Claim left with none isn't supported any more.
    """

    def cites(ref: EvidenceRef) -> bool:
        # Claims made before IDs were kept are matched by the Evidence text.
        return ref.id == evidence_id if ref.id is not None else ref.text == text

    gone = [ref for ref in claim.evidence if cites(ref)]
    if not gone:
        return False, True
    if submitted:
        for ref in gone:
            ref.deleted = True
        return True, True
    claim.evidence = [ref for ref in claim.evidence if not cites(ref)]
    return True, bool(claim.evidence)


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

    def still_supported(claim: Claim) -> bool:
        nonlocal changed
        touched, supported = _drop_evidence(claim, evidence_id, text, submitted)
        changed = changed or touched
        if not supported:
            removed.append(listed(claim.text, EVIDENCE_DELETED, claim.id))
        return supported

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
    """Change the Matches, Packs and Form answers that relied on an Evidence item being
    deleted."""
    conn.execute(
        # Ratings made before Evidence IDs were kept are matched by the Evidence text.
        f"""UPDATE matches m SET profile_changed = true,
               profile_change = {_change_with("deleted")}
           WHERE m.user_id = %s
             AND NOT {has_application("m.job_posting_id", "m.user_id")}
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
        pack_versions.unkeep_absent(listing, pack_versions.placed_ids(resume, letter))
        # Changed documents need reviewing again; a Submitted Pack's review stays.
        pack_versions.rewrite(
            conn, user_id, pack["id"], resume, letter, listing + removed, pack["submitted"]
        )
    _take_out_of_form_answers(conn, user_id, evidence_id, text)


def _take_out_of_form_answers(conn: Any, user_id: UUID, evidence_id: int, text: str) -> None:
    """Form answers follow the Pack's rule: a sentence left with no Evidence is listed as
    removed, and a Submitted Application's answers stay as they were sent."""
    rows = conn.execute(
        """SELECT f.id, f.answer, f.removed, a.submitted_at IS NOT NULL AS submitted
           FROM form_answers f
           JOIN applications a ON a.id = f.application_id AND a.user_id = f.user_id
           WHERE f.user_id = %s AND f.answer IS NOT NULL
           FOR UPDATE OF f""",
        (user_id,),
    ).fetchall()
    for row in rows:
        sentences = [Claim(**s) for s in row["answer"]]
        removed = [Removed(**r) for r in row["removed"]]
        if take_out_of_answer(sentences, removed, evidence_id, text, row["submitted"]):
            conn.execute(
                "UPDATE form_answers SET answer = %s, removed = %s WHERE id = %s AND user_id = %s",
                (
                    Jsonb([s.model_dump() for s in sentences]),
                    Jsonb([r.model_dump() for r in removed]),
                    row["id"],
                    user_id,
                ),
            )


def take_out_of_answer(
    sentences: list[Claim], removed: list[Removed], evidence_id: int, text: str, submitted: bool
) -> bool:
    """Take a deleted Evidence item out of one Form answer, changing it in place, by the Pack's
    rule: a sentence left with no Evidence joins the removed list. Returns whether it changed."""
    kept, changed = [], False
    for sentence in sentences:
        touched, supported = _drop_evidence(sentence, evidence_id, text, submitted)
        changed = changed or touched
        if supported:
            kept.append(sentence)
        else:
            removed.append(
                Removed(
                    text=sentence.text, kind=EVIDENCE_DELETED.kind, reason=EVIDENCE_DELETED.reason
                )
            )
    sentences[:] = kept
    return changed
