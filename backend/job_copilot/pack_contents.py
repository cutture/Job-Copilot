"""What an Application Pack holds: the writer's drafts, the resume and cover letter assembled
from them, and the Claims removed from them. Pack writing, Pack versions and evidence changes
all work on these, so they live apart from the model calls that write them."""

from collections.abc import Callable
from typing import Any, Literal, NamedTuple, TypedDict
from uuid import UUID

from pydantic import BaseModel, model_validator

from job_copilot.evidence_snapshot import EvidenceSnapshot
from job_copilot.profile import SectionKind, SectionSpec

NEXT_STEP = (
    "If it's true, add Evidence for it to your Profile, then Check again. "
    "Otherwise, leave it out, or keep it anyway if you're sure it's true."
)


# The heading each standard section shows unless the person's own resume names it otherwise.
HEADINGS: dict[SectionKind, str] = {
    "summary": "Summary",
    "skills": "Skills",
    "experience": "Experience",
    "education": "Education",
    "qualifications": "Qualifications",
    "affiliations": "Affiliations",
    "certifications": "Certifications",
}
RemovedKind = Literal["stretched", "invented", "unchecked", "with_heading", "evidence_deleted"]


class DraftClaim(TypedDict):
    """A Claim as the writer drafted it, before Verification."""

    id: str
    text: str
    evidence: list[int]


class DraftRole(TypedDict):
    heading: DraftClaim
    lines: list[DraftClaim]


class DraftGroup(TypedDict):
    heading: DraftClaim
    claims: list[DraftClaim]


class DraftSection(TypedDict):
    """A resume section as the writer drafted it. Experience holds roles; the rest hold Claims,
    and Skills may also hold named groups of them."""

    kind: SectionKind
    heading: str
    claims: list[DraftClaim]
    groups: list[DraftGroup]
    roles: list[DraftRole]


class Removal(NamedTuple):
    kind: RemovedKind
    reason: str


UNCHECKED = Removal("unchecked", "Verification couldn't check it.")
WITH_HEADING = Removal("with_heading", "Its job heading was taken out.")
EVIDENCE_DELETED = Removal("evidence_deleted", "Its Evidence was deleted from your Profile.")


TOO_LONG = Removal("unchecked", "It's too long to check.")
EMPTY_GROUP = Removal("unchecked", "None of the skills under it could be kept.")


class PackState(TypedDict, total=False):
    user_id: UUID
    # The resume's sections, in order.
    sections: list[SectionSpec]
    # None when the Pack isn't for a saved Application, as in an Eval Run.
    application_id: UUID | None
    posting: str
    requirements: list[dict[str, Any]]
    evidence: EvidenceSnapshot
    # The person's Change Requests for this version, oldest first.
    change_requests: list[str]
    # Set for Check again, whose Verification call is counted apart from writing Packs.
    check_again: bool
    resume: list[DraftSection]
    cover_letter: list[list[DraftClaim]]
    # The model that wrote the Pack.
    model: str
    supported: dict[str, list[int]]
    removed: dict[str, Removal]


class EvidenceRef(BaseModel):
    text: str
    origin: str
    # The Evidence was deleted after this Pack was Submitted; the Pack stays as it was sent.
    deleted: bool = False
    # The Evidence item's ID; None for a Profile fact, and for Packs made before IDs were kept.
    id: int | None = None


class Claim(BaseModel):
    text: str
    evidence: list[EvidenceRef]
    # Its ID in the Pack's draft, so a kept or returned Claim is placed where it was written.
    id: str | None = None
    # Kept with Keep Anyway: it has no Evidence and never counts as supported.
    kept: bool = False


class Role(BaseModel):
    heading: Claim
    lines: list[Claim]


class Group(BaseModel):
    """Skills under a heading of their own, such as "Attention to Detail"."""

    heading: Claim
    claims: list[Claim]


class Section(BaseModel):
    kind: SectionKind
    # A custom section's heading is the one the person named.
    heading: str
    # Experience holds roles; every other kind holds Claims, and Skills may also hold groups.
    claims: list[Claim] = []
    groups: list[Group] = []
    roles: list[Role] = []

    @model_validator(mode="after")
    def _well_formed(self) -> "Section":
        if not self.heading.strip():
            raise ValueError("A resume section needs a heading")
        if self.roles and self.kind != "experience":
            raise ValueError("Only Experience holds roles")
        if self.groups and self.kind != "skills":
            raise ValueError("Only Skills holds groups")
        self.groups = [group for group in self.groups if group.claims]
        return self

    def filled(self) -> bool:
        return bool(self.claims or self.groups or self.roles)

    def all_claims(self) -> list[Claim]:
        """Every Claim in the section, in the order it's shown."""
        groups = [claim for group in self.groups for claim in (group.heading, *group.claims)]
        roles = [claim for role in self.roles for claim in (role.heading, *role.lines)]
        return [*self.claims, *groups, *roles]


class Resume(BaseModel):
    """The resume's sections, in the order they're shown, each with at least one Claim."""

    sections: list[Section]

    @model_validator(mode="before")
    @classmethod
    def _from_fixed_sections(cls, data: Any) -> Any:
        # Packs saved before sections existed hold fixed Skills, Experience and Education.
        if not isinstance(data, dict) or "sections" in data:
            return data
        fixed = [
            Section(kind="skills", heading=HEADINGS["skills"], claims=data.get("skills", [])),
            Section(
                kind="experience", heading=HEADINGS["experience"], roles=data.get("experience", [])
            ),
            Section(
                kind="education", heading=HEADINGS["education"], claims=data.get("education", [])
            ),
        ]
        return {"sections": fixed}

    @model_validator(mode="after")
    def _without_empty_sections(self) -> "Resume":
        self.sections = [section for section in self.sections if section.filled()]
        return self

    def all_claims(self) -> list[Claim]:
        """Every Claim in the resume, in the order it's shown."""
        return [claim for section in self.sections for claim in section.all_claims()]


class CoverLetter(BaseModel):
    paragraphs: list[list[Claim]]


class RemovedClaim(BaseModel):
    text: str
    kind: RemovedKind
    reason: str
    next_step: str
    # Its ID in the Pack's draft; None for Packs written before drafts were saved.
    id: str | None = None
    # Kept with Keep Anyway, so it's in the documents too.
    kept: bool = False


class Removed(BaseModel):
    """A sentence taken out of a Form answer, and why."""

    text: str
    kind: str
    reason: str


class ListedClaim(RemovedClaim):
    """A Removed Claim as the person sees it, with what they can do about it."""

    # Why Keep Anyway isn't offered, or None when it is.
    cant_keep: str | None
    # Whether Check again could bring it back, once they've added Evidence.
    can_check: bool


# --- Assembling the documents ------------------------------------------------------------


def listed(text: str, removal: Removal, claim_id: str | None = None) -> RemovedClaim:
    return RemovedClaim(
        text=text, kind=removal.kind, reason=removal.reason, next_step=NEXT_STEP, id=claim_id
    )


def regroup(
    groups: list[tuple[Claim | None, list[Claim]]], drop: Callable[[Claim], None]
) -> tuple[list[Group], list[Claim]]:
    """Each group's kept name and skills, as groups, and the skills of any whose name went.

    Skills stay true without their group's name, so they're kept ungrouped. A name left with
    no skills under it goes too, through drop.
    """
    kept: list[Group] = []
    loose: list[Claim] = []
    for heading, skills in groups:
        if heading is None:
            loose += skills
        elif skills:
            kept.append(Group(heading=heading, claims=skills))
        else:
            drop(heading)
    return kept, loose


# Gives a draft Claim's Claim, or None. A forced removal, such as losing its job heading, says
# it can't be placed whatever else is true of it.
Verified = Callable[[DraftClaim, Removal | None], Claim | None]


def assemble(
    drafted: list[DraftSection],
    letter: list[list[DraftClaim]],
    verified: Verified,
    empty_group: Callable[[Claim], None],
) -> tuple[Resume, CoverLetter]:
    """The documents from a draft, each Claim verified() gives in the place it was written."""

    def all_verified(drafts: list[DraftClaim]) -> list[Claim]:
        return [c for c in (verified(d, None) for d in drafts) if c]

    sections = []
    for section in drafted:
        roles = []
        for role in section["roles"]:
            heading = verified(role["heading"], None)
            if heading:
                roles.append(Role(heading=heading, lines=all_verified(role["lines"])))
            else:
                # A line without its role's heading would read as part of another role.
                for line in role["lines"]:
                    verified(line, WITH_HEADING)
        groups, loose = regroup(
            [(verified(g["heading"], None), all_verified(g["claims"])) for g in section["groups"]],
            empty_group,
        )
        sections.append(
            Section(
                kind=section["kind"],
                heading=section["heading"],
                claims=[*all_verified(section["claims"]), *loose],
                groups=groups,
                roles=roles,
            )
        )
    paragraphs = [p for p in map(all_verified, letter) if p]
    return Resume(sections=sections), CoverLetter(paragraphs=paragraphs)


def resume_drafts(resume: list[DraftSection]) -> list[DraftClaim]:
    return [
        draft
        for section in resume
        for draft in (
            *section["claims"],
            *(d for group in section["groups"] for d in (group["heading"], *group["claims"])),
            *(d for role in section["roles"] for d in (role["heading"], *role["lines"])),
        )
    ]
