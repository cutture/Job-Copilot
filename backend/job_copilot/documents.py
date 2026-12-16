"""The DOCX renderer: files of a verified Application Pack, in two pairs. pdf.py draws the same
two layouts as PDF, and downloads.py serves both.

It takes only the saved documents, which hold verified Claims and no Removed Claims, and writes
only their text: no Evidence, labels, tables, text boxes, headers, footers or images. Both pairs
are one column, with the resume's sections in the order the Pack holds them.

- The styled pair, the default: a two-tone name, one contact line under it, accent headings on a
  light shaded band with a thin rule, right-aligned dates and Skills in two page columns.
- The plain pair: the same text with no styling, for portals that choke on any.

Every file passes the ATS parsing check before it can be downloaded.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from typing import NamedTuple

from docx import Document
from docx.document import Document as DocumentObject
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.text.paragraph import Paragraph

from job_copilot.pack_contents import (
    Claim,
    CoverLetter,
    Group,
    Resume,
    Role,
    Section,
)
from job_copilot.profile import DEFAULT_ACCENT, AccentColour

# Each accent colour: its text colour, and the light band behind headings. Text stays dark on
# light, so every pairing keeps its contrast.
ACCENTS: dict[AccentColour, tuple[str, str]] = {
    "navy": ("1F3A5F", "EAF0F6"),
    "teal": ("0F5E5E", "E5F1F1"),
    "burgundy": ("7A1F3D", "F6EAEE"),
    "gold": ("7A5C10", "F6F0E0"),
}
DARK = RGBColor(0x33, 0x33, 0x33)
# The photo's width at the start of the styled resume's name line.
PHOTO_WIDTH = Inches(0.75)
# A date range closing a role's heading, such as "Jan 2021 to present", set at the right margin.
DATES = re.compile(
    r",?\s*((?:[A-Z][a-z]{2,8}\.?\s+)?(?:19|20)\d{2}\s*(?:-|–|—|to|until)\s*"
    r"(?:(?:[A-Z][a-z]{2,8}\.?\s+)?(?:19|20)\d{2}|[Pp]resent|[Nn]ow|[Cc]urrent|[Tt]oday))\s*$"
)


@dataclass(frozen=True)
class Signature:
    """Who the files are from: the name, contact line, Accent colour and photo at their top.

    The plain pair shows only the name and contact line, and only the styled resume the photo.
    """

    name: str | None
    contact: str | None
    accent: AccentColour = DEFAULT_ACCENT
    photo: bytes | None = None


class Layout(NamedTuple):
    """How one renderer draws each part of a resume section. What each returns is ignored."""

    heading: Callable[[str], object]
    summary: Callable[[str], object]
    skills: Callable[[list[Claim]], object]
    group: Callable[[Group], object]
    claim: Callable[[str], object]
    role: Callable[[Role], object]


def draw_sections(resume: Resume, layout: Layout) -> None:
    """Each section in the Pack's order: its heading, its Claims as its kind lays them out, then
    its Roles. Every renderer goes through here, so none lays out a kind differently."""
    for section in resume.sections:
        layout.heading(section.heading)
        if section.kind == "summary":
            layout.summary(summary_text(section))
        elif section.kind == "skills":
            if section.claims:
                layout.skills(section.claims)
            for group in section.groups:
                layout.group(group)
        else:
            for claim in section.claims:
                layout.claim(claim.text)
        for role in section.roles:
            layout.role(role)


def split_dates(heading: str) -> tuple[str, str | None]:
    """A role heading without its closing date range, and that range if it has one."""
    match = DATES.search(heading)
    if match is None or match.start() == 0:
        return heading, None
    return heading[: match.start()].rstrip(" ,"), match.group(1)


def _blank_document(name: str | None, title: str) -> DocumentObject:
    document = Document()
    # python-docx would otherwise name itself as the author.
    document.core_properties.author = name or ""
    document.core_properties.title = title
    document.core_properties.comments = ""
    # The template's own dates would otherwise say 2013.
    now = datetime.now(UTC)
    document.core_properties.created = now
    document.core_properties.modified = now
    return document


def _bytes(document: DocumentObject) -> bytes:
    out = BytesIO()
    document.save(out)
    return out.getvalue()


# --- The plain pair ----------------------------------------------------------------------


def _header(document: DocumentObject, name: str | None, contact: str | None) -> None:
    if name:
        document.add_paragraph().add_run(name).bold = True
    if contact:
        document.add_paragraph(contact)


def summary_text(section: Section) -> str:
    """The Summary's checked sentences, as one paragraph."""
    return " ".join(sentence.text for sentence in section.claims)


def paragraph_text(paragraph: list[Claim]) -> str:
    """A cover letter paragraph's checked sentences, as one paragraph."""
    return " ".join(sentence.text for sentence in paragraph)


def resume_docx(resume: Resume, signature: Signature) -> bytes:
    document = _blank_document(signature.name, "Resume")
    _header(document, signature.name, signature.contact)

    def group(group: Group) -> None:
        grouped = document.add_paragraph()
        grouped.add_run(f"{group.heading.text}: ").bold = True
        grouped.add_run(", ".join(skill.text for skill in group.claims))

    def role(role: Role) -> None:
        document.add_paragraph().add_run(role.heading.text).bold = True
        for line in role.lines:
            document.add_paragraph(line.text, style="List Bullet")

    draw_sections(
        resume,
        Layout(
            heading=lambda text: document.add_heading(text, level=2),
            summary=lambda text: document.add_paragraph(text),
            skills=lambda skills: document.add_paragraph(", ".join(s.text for s in skills)),
            group=group,
            claim=lambda text: document.add_paragraph(text),
            role=role,
        ),
    )
    return _bytes(document)


def cover_letter_docx(letter: CoverLetter, signature: Signature) -> bytes:
    document = _blank_document(signature.name, "Cover letter")
    _header(document, signature.name, signature.contact)
    for paragraph in letter.paragraphs:
        document.add_paragraph(paragraph_text(paragraph))
    if signature.name:
        document.add_paragraph(signature.name)
    return _bytes(document)


# --- The styled pair ---------------------------------------------------------------------


def _styled_document(name: str | None, title: str) -> DocumentObject:
    document = _blank_document(name, title)
    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = DARK
    for page in document.sections:
        page.left_margin = page.right_margin = Inches(0.75)
        page.top_margin = page.bottom_margin = Inches(0.6)
    return document


def _rule_and_band(paragraph: Paragraph, colour: str, fill: str | None = None) -> None:
    """A thin rule under the paragraph, and a light band behind it when `fill` is given."""
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for key, value in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", colour)):
        bottom.set(qn(f"w:{key}"), value)
    borders.append(bottom)
    properties.append(borders)
    if fill:
        shading = OxmlElement("w:shd")
        for key, value in (("val", "clear"), ("color", "auto"), ("fill", fill)):
            shading.set(qn(f"w:{key}"), value)
        properties.append(shading)


def _run(
    paragraph: Paragraph, text: str, colour: RGBColor, size: float, bold: bool = False
) -> None:
    run = paragraph.add_run(text)
    run.font.color.rgb = colour
    run.font.size = Pt(size)
    run.bold = bold


def _round_photo(line: Paragraph, photo: bytes) -> None:
    """The person's photo, small and round, at the start of the line."""
    run = line.add_run()
    run.add_picture(BytesIO(photo), width=PHOTO_WIDTH)
    shape = run._r.find(".//" + qn("a:prstGeom"))
    if shape is not None:
        shape.set("prst", "ellipse")
    line.add_run("  ")


def _styled_header(document: DocumentObject, signature: Signature) -> None:
    name, contact, accent, photo = (
        signature.name,
        signature.contact,
        signature.accent,
        signature.photo,
    )
    colour = RGBColor.from_string(ACCENTS[accent][0])
    if photo and not name:
        _round_photo(document.add_paragraph(), photo)
    if name:
        line = document.add_paragraph()
        if photo:
            _round_photo(line, photo)
        first, _, surname = name.rpartition(" ")
        if first:
            _run(line, f"{first} ", DARK, 24, bold=True)
        _run(line, surname, colour, 24, bold=True)
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        line.paragraph_format.space_after = Pt(2)
    if contact:
        line = document.add_paragraph()
        _rule_and_band(line, ACCENTS[accent][0])
        _run(line, contact, DARK, 10)
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER


def _heading(document: DocumentObject, text: str, accent: AccentColour) -> None:
    colour, fill = ACCENTS[accent]
    line = document.add_paragraph()
    _rule_and_band(line, colour, fill)
    _run(line, text, RGBColor.from_string(colour), 11, bold=True)
    line.runs[0].font.all_caps = True
    line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    line.paragraph_format.space_before = Pt(10)
    line.paragraph_format.space_after = Pt(4)


def _columns(document: DocumentObject, count: int) -> None:
    """Start a run of `count` page columns, which an ATS reads in order, unlike a table."""
    columns = document.add_section(WD_SECTION.CONTINUOUS)._sectPr.find(qn("w:cols"))
    if columns is None:
        columns = OxmlElement("w:cols")
        document.sections[-1]._sectPr.append(columns)
    columns.set(qn("w:num"), str(count))
    columns.set(qn("w:space"), "360")
    # python-docx ends the earlier run with an empty paragraph, which would show as a blank line;
    # the run's end moves into the paragraph before it instead.
    *_, before, empty = document.paragraphs
    break_ = empty._p.pPr.find(qn("w:sectPr"))  # type: ignore[union-attr]
    before._p.get_or_add_pPr().append(break_)
    empty._p.getparent().remove(empty._p)


def _skill_columns(document: DocumentObject, skills: list[Claim]) -> None:
    _columns(document, 2)
    for skill in skills:
        document.add_paragraph(skill.text, style="List Bullet")
    _columns(document, 1)


def styled_resume_docx(resume: Resume, signature: Signature) -> bytes:
    document = _styled_document(signature.name, "Resume")
    _styled_header(document, signature)
    page = document.sections[0]
    right_margin_tab = page.page_width - page.left_margin - page.right_margin  # type: ignore[operator]

    def group(group: Group) -> None:
        _run(document.add_paragraph(), group.heading.text, DARK, 10.5, bold=True)
        _skill_columns(document, group.claims)

    def role(role: Role) -> None:
        title, dates = split_dates(role.heading.text)
        line = document.add_paragraph()
        line.paragraph_format.tab_stops.add_tab_stop(right_margin_tab, WD_TAB_ALIGNMENT.RIGHT)
        line.paragraph_format.space_before = Pt(6)
        _run(line, title, DARK, 10.5, bold=True)
        if dates:
            _run(line, f"\t{dates}", DARK, 10)
        for bullet in role.lines:
            document.add_paragraph(bullet.text, style="List Bullet")

    draw_sections(
        resume,
        Layout(
            heading=lambda text: _heading(document, text, signature.accent),
            summary=lambda text: document.add_paragraph(text),
            skills=lambda skills: _skill_columns(document, skills),
            group=group,
            claim=lambda text: document.add_paragraph(text),
            role=role,
        ),
    )
    return _bytes(document)


def styled_cover_letter_docx(letter: CoverLetter, signature: Signature) -> bytes:
    """The photo is the resume's alone, so the letter's header never draws it."""
    document = _styled_document(signature.name, "Cover letter")
    _styled_header(document, Signature(signature.name, signature.contact, signature.accent))
    for paragraph in letter.paragraphs:
        line = document.add_paragraph(paragraph_text(paragraph))
        line.paragraph_format.space_after = Pt(8)
    if signature.name:
        document.add_paragraph(signature.name)
    return _bytes(document)
