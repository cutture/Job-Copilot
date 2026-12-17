"""The Evidence a model step sends, taken once per step: numbered, masked, cited, and checked for
what has gone since. Only Confirmed Evidence is taken, and a model sees each item only by its
number and masked text."""

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import UUID

from job_copilot.db import connect
from job_copilot.profile import confirmed_evidence, ensure_profile, for_model

if TYPE_CHECKING:
    from job_copilot.pack_contents import EvidenceRef

# The number Education is cited by; real Evidence IDs start at 1. Only the steps that write see it.
EDUCATION_NUMBER = 0


@dataclass(frozen=True)
class _Item:
    text: str
    origin: str
    # The Evidence item's ID; None for Education and for an Eval Case's invented Evidence.
    id: int | None


class Gone(NamedTuple):
    """An Evidence item deleted or no longer Confirmed since the snapshot was taken."""

    id: int
    text: str


@dataclass(frozen=True)
class EvidenceSnapshot:
    user_id: UUID
    # By number: an Evidence item's ID, or its place in an Eval Case.
    items: MappingProxyType[int, _Item]
    # Masked in every copy sent.
    name: str | None
    contact: str | None

    @classmethod
    def taken(cls, user_id: UUID) -> "EvidenceSnapshot":
        """The person's Confirmed Evidence now, with their Education."""
        items = {e.id: _Item(e.text, e.origin, e.id) for e in confirmed_evidence(user_id)}
        with connect() as conn:
            ensure_profile(conn, user_id)
            name, contact, education = _profile_of(conn, user_id)
        if education:
            items[EDUCATION_NUMBER] = _education(education)
        return cls(user_id, MappingProxyType(items), name, contact)

    @classmethod
    def of_case(cls, user_id: UUID, texts: list[str], education: str | None) -> "EvidenceSnapshot":
        """An Eval Case's invented Evidence, numbered from 1, masked with the person's name."""
        items = {n: _Item(text, "self_reported", None) for n, text in enumerate(texts, start=1)}
        if education is not None:
            items[EDUCATION_NUMBER] = _education(education)
        with connect() as conn:
            name, contact, _ = _profile_of(conn, user_id)
        return cls(user_id, MappingProxyType(items), name, contact)

    def rating_view(self) -> "EvidenceSnapshot":
        """The same Evidence without Education, as rating sees it."""
        items = {n: item for n, item in self.items.items() if n != EDUCATION_NUMBER}
        return replace(self, items=MappingProxyType(items))

    def sent(self) -> list[dict[str, Any]]:
        """The Evidence as a model receives it: each item's number and masked text."""
        return [
            {"number": n, "text": for_model(item.text, self.name, self.contact)}
            for n, item in self.items.items()
        ]

    def cited(self, raw: Any) -> list[int]:
        """The numbers of this Evidence that a model's answer cites, each once: whole numbers only.
        True, "2" and 2.0 cite nothing, so a model can't make a Requirement or Claim look supported
        by accident."""
        whole = [n for n in raw if type(n) is int] if isinstance(raw, list) else []
        return [n for n in dict.fromkeys(whole) if n in self.items]

    def text(self, number: int) -> str:
        return self.items[number].text

    def ref(self, number: int) -> "EvidenceRef":
        """The Evidence a Claim keeps when it cites this number."""
        # Imported here: a Pack's contents hold a snapshot, so they import this module.
        from job_copilot.pack_contents import EvidenceRef

        item = self.items[number]
        return EvidenceRef(text=item.text, origin=item.origin, id=item.id)

    def gone_since(self, conn: Any) -> list[Gone]:
        """The items deleted or no longer Confirmed since this was taken, in the caller's
        transaction. A corrected text isn't gone: it counts as new Evidence.

        The rows still there are locked for share until the caller commits, so a deletion in
        progress is waited for and seen, and one that starts later waits for what the caller
        saves. A deletion takes the Evidence before the Matches, Packs and Form answers it
        changes, and a rating, Form answers and Check again read this before saving theirs, so
        they can't deadlock. Pack writing holds
        its own Pack first, which a deletion never waits for: it changes only ready Packs."""
        still = {
            row["id"]
            for row in conn.execute(
                """SELECT id FROM evidence WHERE user_id = %s AND confirmed AND id = ANY(%s)
                   FOR SHARE""",
                (self.user_id, [item.id for item in self.items.values() if item.id is not None]),
            ).fetchall()
        }
        return [
            Gone(i.id, i.text)
            for i in self.items.values()
            if i.id is not None and i.id not in still
        ]


def _education(education: str) -> _Item:
    return _Item(f"Education: {education}", "profile", None)


def _profile_of(conn: Any, user_id: UUID) -> tuple[str | None, str | None, str | None]:
    """The name and contact to mask, and the Education; all None without a Profile."""
    row: Any = conn.execute(
        "SELECT name, contact, education FROM profiles WHERE user_id = %s", (user_id,)
    ).fetchone()
    return (row["name"], row["contact"], row["education"]) if row else (None, None, None)
