"""
Make a formatted resume from the frontend resume builder's answers.

One design ("Classic": centered name, a line under each section heading, dates on the right;
sections: summary, work experience, projects, skills, licenses, education, awards)
in three forms from the same sections: a PDF (laid out by PyMuPDF from an HTML template), an
editable Word file (python-docx), and a picture of the PDF's first page for the preview.

Nothing is stored. The answers include the person's name and contact details, so callers
must not log them.
"""

import io
from dataclasses import dataclass, field
from html import escape
from typing import List, Optional

import pymupdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from pydantic import BaseModel, Field

TEXT = 300
LONG_TEXT = 1000

# -- the answers ----------------------------------------------------------------------------


class DraftJob(BaseModel):
    title: str = Field("", max_length=TEXT)
    company: str = Field("", max_length=TEXT)
    dates: str = Field("", max_length=60, description='e.g. "2021 - Present"')
    duties: List[str] = Field(default_factory=list, max_length=20)


class DraftSchool(BaseModel):
    degree: str = Field("", max_length=TEXT)
    field: str = Field("", max_length=TEXT)
    school: str = Field("", max_length=TEXT)
    year: str = Field("", max_length=20)


class DraftProject(BaseModel):
    name: str = Field("", max_length=TEXT)
    year: str = Field("", max_length=20)
    link: str = Field("", max_length=TEXT, description="Shown as text, e.g. a portfolio address")
    details: List[str] = Field(default_factory=list, max_length=10)


class DraftAward(BaseModel):
    name: str = Field("", max_length=TEXT)
    giver: str = Field("", max_length=TEXT, description="Who gave it, e.g. an employer or school")
    year: str = Field("", max_length=20)


class ResumeDraft(BaseModel):
    """What the resume builder sends. Every part is optional."""

    name: str = Field("", max_length=120)
    city: str = Field("", max_length=TEXT)
    phone: str = Field("", max_length=60)
    email: str = Field("", max_length=TEXT)
    summary: str = Field("", max_length=LONG_TEXT)
    jobs: List[DraftJob] = Field(default_factory=list, max_length=10)
    skills: List[str] = Field(default_factory=list, max_length=60)
    certifications: List[str] = Field(default_factory=list, max_length=30)
    education: List[DraftSchool] = Field(default_factory=list, max_length=5)
    projects: List[DraftProject] = Field(default_factory=list, max_length=10)
    awards: List[DraftAward] = Field(default_factory=list, max_length=10)


# -- the sections both forms are made from ------------------------------------------------


@dataclass
class Entry:
    heading: str  # bold, left
    right: str = ""  # dates or year, right
    sub: str = ""  # italic line below
    bullets: List[str] = field(default_factory=list)


@dataclass
class Section:
    title: str
    text: str = ""  # a paragraph (summary) or a comma list (skills)
    entries: List[Entry] = field(default_factory=list)


def _clean(text: Optional[str], limit: int = TEXT) -> str:
    return " ".join((text or "").split())[:limit]


def _unique(items: List[str]) -> List[str]:
    seen, out = set(), []
    for item in items:
        text = _clean(item)
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def contact_line(draft: ResumeDraft) -> str:
    parts = (_clean(draft.city), _clean(draft.phone), _clean(draft.email))
    return " | ".join(part for part in parts if part)


def sections(draft: ResumeDraft) -> List[Section]:
    out: List[Section] = []
    summary = _clean(draft.summary, LONG_TEXT)
    if summary:
        out.append(Section("Summary", text=summary))
    jobs = []
    for job in draft.jobs:
        title, company = _clean(job.title), _clean(job.company)
        if not (title or company):
            continue
        bullets = [_clean(d, LONG_TEXT).lstrip("-*• ").strip() for d in job.duties]
        jobs.append(Entry(heading=title or company, right=_clean(job.dates, 60),
                          sub=company if title else "", bullets=[b for b in bullets if b]))
    if jobs:
        out.append(Section("Work experience", entries=jobs))
    projects = []
    for project in draft.projects:
        name = _clean(project.name)
        if not name:
            continue
        details = [_clean(d, LONG_TEXT).lstrip("-*\u2022 ").strip() for d in project.details]
        projects.append(Entry(heading=name, right=_clean(project.year, 20),
                              sub=_clean(project.link), bullets=[d for d in details if d]))
    if projects:
        out.append(Section("Projects", entries=projects))
    skills = _unique(draft.skills)
    if skills:
        out.append(Section("Skills", text=", ".join(skills)))
    licenses = _unique(draft.certifications)
    if licenses:
        out.append(Section("Licenses and certifications", text=", ".join(licenses)))
    schools = []
    for school in draft.education:
        degree = ", ".join(p for p in (_clean(school.degree), _clean(school.field)) if p)
        if degree or _clean(school.school):
            schools.append(Entry(heading=degree or _clean(school.school),
                                 right=_clean(school.year, 20),
                                 sub=_clean(school.school) if degree else ""))
    if schools:
        out.append(Section("Education", entries=schools))
    awards = [Entry(heading=_clean(a.name), right=_clean(a.year, 20), sub=_clean(a.giver))
              for a in draft.awards if _clean(a.name)]
    if awards:
        out.append(Section("Awards", entries=awards))
    return out


# -- PDF ------------------------------------------------------------------------------------

PAGE = pymupdf.paper_rect("letter")
MARGIN = 50  # points, about 0.7 inch

CSS = """
body { font-family: serif; font-size: 10.5pt; color: #111111; }
h1 { font-size: 24pt; text-align: center; margin: 0; }
.contact { text-align: center; margin: 3pt 0 8pt 0; color: #333333; }
h2 { font-size: 11.5pt; border-bottom: 1px solid #111111; margin: 11pt 0 4pt 0;
     padding-bottom: 1pt; }
p { margin: 0 0 3pt 0; }
ul { margin: 1pt 0 5pt 14pt; padding: 0; }
li { margin: 0 0 1pt 0; }
table.row { width: 100%; margin: 3pt 0 0 0; border-collapse: collapse; border-spacing: 0; }
td { padding: 0; }
td.right { text-align: right; font-style: italic; }
.sub { font-style: italic; color: #333333; }
"""


def resume_html(draft: ResumeDraft) -> str:
    parts = []
    name, contact = _clean(draft.name, 120), contact_line(draft)
    if name:
        parts.append(f"<h1>{escape(name)}</h1>")
    if contact:
        parts.append(f"<p class='contact'>{escape(contact)}</p>")
    for section in sections(draft):
        parts.append(f"<h2>{escape(section.title)}</h2>")
        if section.text:
            parts.append(f"<p>{escape(section.text)}</p>")
        for entry in section.entries:
            parts.append(
                f"<table class='row'><tr><td><b>{escape(entry.heading)}</b></td>"
                f"<td class='right'>{escape(entry.right)}</td></tr></table>")
            if entry.sub:
                parts.append(f"<p class='sub'>{escape(entry.sub)}</p>")
            if entry.bullets:
                parts.append("<ul>" + "".join(f"<li>{escape(b)}</li>" for b in entry.bullets)
                             + "</ul>")
    return "".join(parts) or "<p>&nbsp;</p>"


def render_pdf(draft: ResumeDraft) -> bytes:
    story = pymupdf.Story(html=resume_html(draft), user_css=CSS)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    where = PAGE + (MARGIN, MARGIN, -MARGIN, -MARGIN)
    more = 1
    while more:
        device = writer.begin_page(PAGE)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    # Set the title so the PDF viewer and file list show it
    doc = pymupdf.open("pdf", buffer.getvalue())
    title = f"Resume - {_clean(draft.name, 120)}" if _clean(draft.name) else "Resume"
    doc.set_metadata({"title": title, "creator": "JobConnect resume builder"})
    return doc.tobytes(garbage=3, deflate=True)


def render_preview(draft: ResumeDraft, dpi: int = 110) -> tuple[bytes, int]:
    """A PNG of the PDF's first page, and the number of pages."""
    doc = pymupdf.open("pdf", render_pdf(draft))
    return doc[0].get_pixmap(dpi=dpi).tobytes("png"), doc.page_count


# -- Word -------------------------------------------------------------------------------------

FONT = "Times New Roman"
TEXT_WIDTH = Inches(8.5) - 2 * Inches(0.7)


def _bottom_border(paragraph) -> None:
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for key, value in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"),
                       ("w:color", "111111")):
        bottom.set(qn(key), value)
    border.append(bottom)
    paragraph._p.get_or_add_pPr().append(border)


def _paragraph(doc, text="", *, size=10.5, bold=False, italic=False, align=None,
               before=0, after=3, color=None, style=None):
    paragraph = doc.add_paragraph(style=style)
    fmt = paragraph.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    if align is not None:
        paragraph.alignment = align
    if text:
        _run(paragraph, text, size=size, bold=bold, italic=italic, color=color)
    return paragraph


def _run(paragraph, text, *, size=10.5, bold=False, italic=False, color=None):
    run = paragraph.add_run(text)
    run.font.name, run.font.size, run.bold, run.italic = FONT, Pt(size), bold, italic
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    return run


def render_docx(draft: ResumeDraft) -> bytes:
    doc = Document()
    for part in doc.sections:
        part.page_width, part.page_height = Inches(8.5), Inches(11)
        part.left_margin = part.right_margin = Inches(0.7)
        part.top_margin = part.bottom_margin = Inches(0.7)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = FONT, Pt(10.5)
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    doc.core_properties.title = (f"Resume - {_clean(draft.name, 120)}" if _clean(draft.name)
                                 else "Resume")
    doc.core_properties.author = _clean(draft.name, 120)

    name, contact = _clean(draft.name, 120), contact_line(draft)
    if name:
        _paragraph(doc, name, size=24, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2)
    if contact:
        _paragraph(doc, contact, align=WD_ALIGN_PARAGRAPH.CENTER, after=6, color="333333")
    for section in sections(draft):
        heading = _paragraph(doc, section.title, size=11.5, bold=True, before=10, after=4)
        heading.paragraph_format.keep_with_next = True
        _bottom_border(heading)
        if section.text:
            _paragraph(doc, section.text)
        for entry in section.entries:
            row = _paragraph(doc, before=3, after=0 if entry.sub or entry.bullets else 3)
            row.paragraph_format.tab_stops.add_tab_stop(TEXT_WIDTH, WD_TAB_ALIGNMENT.RIGHT)
            row.paragraph_format.keep_with_next = bool(entry.sub or entry.bullets)
            _run(row, entry.heading, bold=True)
            if entry.right:
                _run(row, "\t" + entry.right, italic=True)
            if entry.sub:
                sub = _paragraph(doc, entry.sub, italic=True, color="333333",
                                 after=0 if entry.bullets else 3)
                sub.paragraph_format.keep_with_next = bool(entry.bullets)
            # A typed bullet character (not Word's list style), so the text keeps it when
            # the file is read back, and the resume reader sees duties as bullets
            for i, bullet in enumerate(entry.bullets):
                item = _paragraph(doc, after=4 if i == len(entry.bullets) - 1 else 0)
                item.paragraph_format.left_indent = Inches(0.3)
                item.paragraph_format.first_line_indent = Inches(-0.15)
                _run(item, "\u2022  " + bullet)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
