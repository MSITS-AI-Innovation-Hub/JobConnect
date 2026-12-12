"""Tests for the formatted resume made from the resume builder's answers (/resumes/build)."""

import base64
import io

import pymupdf
import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi.testclient import TestClient

from jobconnect.api.app import app
from jobconnect.resumes.extract_text import extract_text
from jobconnect.resumes.parse_profile import get_parser
from jobconnect.resumes.resume_builder import ResumeDraft, render_docx, render_pdf, sections

FULL = {
    "name": "Morgan Example",
    "city": "Tupelo, MS",
    "phone": "(555) 010-2020",
    "email": "morgan@example.com",
    "summary": "Dependable shift supervisor with five years in retail.",
    "jobs": [
        {"title": "Shift Supervisor", "company": "Example Market", "dates": "2021 - Present",
         "duties": ["Opened and closed the store", "- Trained new cashiers"]},
        {"title": "Cashier", "company": "Example Grocery", "dates": "2019 - 2021",
         "duties": ["Handled cash"]},
    ],
    "skills": ["Customer service", "Cash handling", "customer service"],
    "certifications": ["ServSafe"],
    "education": [{"degree": "High school diploma", "school": "Example High School",
                   "year": "2018"}],
}


@pytest.fixture
def client():
    return TestClient(app)


def _pdf_text(data: bytes) -> str:
    return "".join(page.get_text() for page in pymupdf.open("pdf", data))


EXTRAS = {
    "projects": [{"name": "Store layout refresh", "year": "2024", "link": "example.com/layout",
                  "details": ["Planned a new layout that cut checkout lines"]},
                 {"name": "", "details": ["No name, left out"]}],
    "awards": [{"name": "Employee of the Month", "giver": "Example Market", "year": "2023"},
               {"name": "", "giver": "No name, left out"}],
}


class TestSections:
    def test_projects_and_awards(self):
        found = sections(ResumeDraft(**FULL, **EXTRAS))
        assert [s.title for s in found] == ["Summary", "Work experience", "Projects", "Skills",
                                            "Licenses and certifications", "Education", "Awards"]
        project = found[2].entries
        assert len(project) == 1
        assert (project[0].heading, project[0].right, project[0].sub) == (
            "Store layout refresh", "2024", "example.com/layout")
        assert project[0].bullets == ["Planned a new layout that cut checkout lines"]
        award = found[-1].entries
        assert len(award) == 1
        assert (award[0].heading, award[0].right, award[0].sub) == (
            "Employee of the Month", "2023", "Example Market")

    def test_projects_and_awards_are_optional(self):
        titles = [s.title for s in sections(ResumeDraft(**FULL))]
        assert "Projects" not in titles and "Awards" not in titles

    def test_order_and_cleanup(self):
        found = sections(ResumeDraft(**FULL))
        assert [s.title for s in found] == ["Summary", "Work experience", "Skills",
                                            "Licenses and certifications", "Education"]
        jobs = found[1].entries
        assert jobs[0].heading == "Shift Supervisor" and jobs[0].right == "2021 - Present"
        assert jobs[0].sub == "Example Market"
        assert jobs[0].bullets == ["Opened and closed the store", "Trained new cashiers"]
        assert found[2].text == "Customer service, Cash handling"

    def test_empty_parts_are_left_out(self):
        assert sections(ResumeDraft()) == []
        only = sections(ResumeDraft(skills=["Forklift"]))
        assert [s.title for s in only] == ["Skills"]
        company_only = sections(ResumeDraft(jobs=[{"company": "Example Market"}]))
        assert company_only[0].entries[0].heading == "Example Market"


class TestFiles:
    def test_pdf_has_everything_in_order(self):
        text = _pdf_text(render_pdf(ResumeDraft(**FULL)))
        order = ["Morgan Example", "morgan@example.com", "Summary", "Work experience",
                 "Shift Supervisor", "2021 - Present", "Trained new cashiers", "Skills",
                 "ServSafe", "Education", "Example High School"]
        positions = [text.index(item) for item in order]
        assert positions == sorted(positions)

    def test_pdf_title_and_accents(self):
        data = render_pdf(ResumeDraft(name="José Muñoz-Nguyễn", skills=["Soldering"]))
        doc = pymupdf.open("pdf", data)
        assert doc.metadata["title"] == "Resume - José Muñoz-Nguyễn"
        assert "José Muñoz-Nguyễn" in doc[0].get_text()

    def test_long_resume_runs_to_more_pages(self):
        jobs = [{"title": f"Job {i}", "company": "Example Co", "dates": "2010 - 2011",
                 "duties": [f"Did task {n} " + "with care " * 30 for n in range(6)]}
                for i in range(10)]
        data = render_pdf(ResumeDraft(name="Long Example", jobs=jobs))
        doc = pymupdf.open("pdf", data)
        assert doc.page_count > 1
        assert "Job 9" in _pdf_text(data)

    def test_empty_draft_still_makes_a_file(self):
        assert pymupdf.open("pdf", render_pdf(ResumeDraft())).page_count == 1
        assert Document(io.BytesIO(render_docx(ResumeDraft())))

    @pytest.mark.parametrize("make, kind", [(render_pdf, "pdf"), (render_docx, "docx")])
    def test_projects_and_awards_are_not_read_as_jobs(self, make, kind):
        data = make(ResumeDraft(**FULL, **EXTRAS))
        extracted = extract_text(io.BytesIO(data), kind)["extracted_text"]
        for text in ("Projects", "Store layout refresh", "Awards", "Employee of the Month"):
            assert text in extracted
        profile = get_parser().parse(extracted)
        titles = [job.title for job in profile.experience]
        assert titles == ["Shift Supervisor", "Cashier"]

    def test_word_file_formatting(self):
        doc = Document(io.BytesIO(render_docx(ResumeDraft(**FULL))))
        paragraphs = [p for p in doc.paragraphs if p.text]
        name = paragraphs[0]
        assert name.text == "Morgan Example"
        assert name.alignment == WD_ALIGN_PARAGRAPH.CENTER
        assert name.runs[0].bold and name.runs[0].font.size.pt == 24
        assert name.runs[0].font.name == "Times New Roman"
        heading = next(p for p in paragraphs if p.text == "Work experience")
        assert heading.runs[0].bold
        assert heading._p.pPr.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pBdr") is not None
        job = next(p for p in paragraphs if p.text.startswith("Shift Supervisor"))
        assert job.text == "Shift Supervisor\t2021 - Present"
        assert job.runs[1].italic
        assert len(job.paragraph_format.tab_stops) == 1
        bullets = [p.text for p in paragraphs if p.text.startswith("\u2022")]
        assert bullets == ["\u2022  Opened and closed the store", "\u2022  Trained new cashiers",
                           "\u2022  Handled cash"]
        assert doc.core_properties.title == "Resume - Morgan Example"
        section = doc.sections[0]
        assert round(section.left_margin.inches, 2) == 0.7

    @pytest.mark.parametrize("make, kind", [(render_pdf, "pdf"), (render_docx, "docx")])
    def test_resume_reader_gets_the_sections_back(self, make, kind):
        extracted = extract_text(io.BytesIO(make(ResumeDraft(**FULL))), kind)
        assert not extracted["needs_ocr"]
        profile = get_parser().parse(extracted["extracted_text"])
        assert {"Customer service", "Cash handling"} <= set(profile.skills)
        jobs = [(job.title, job.company) for job in profile.experience]
        assert jobs == [("Shift Supervisor", "Example Market"), ("Cashier", "Example Grocery")]


class TestEndpoint:
    def test_pdf(self, client):
        response = client.post("/resumes/build?format=pdf", json=FULL)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert 'filename="Resume - Morgan Example.pdf"' in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "no-store"
        assert "Shift Supervisor" in _pdf_text(response.content)

    def test_docx(self, client):
        response = client.post("/resumes/build?format=docx", json=FULL)
        assert response.status_code == 200
        assert "wordprocessingml" in response.headers["content-type"]
        assert 'filename="Resume - Morgan Example.docx"' in response.headers["content-disposition"]
        assert Document(io.BytesIO(response.content)).paragraphs[0].text == "Morgan Example"

    def test_preview(self, client):
        response = client.post("/resumes/build?format=preview", json=FULL)
        body = response.json()
        assert body["pages"] == 1
        assert body["image"].startswith("data:image/png;base64,")
        assert base64.b64decode(body["image"].split(",", 1)[1])[:4] == b"\x89PNG"

    def test_no_name_filename(self, client):
        response = client.post("/resumes/build", json={"skills": ["Forklift"]})
        assert 'filename="Resume.pdf"' in response.headers["content-disposition"]

    def test_limits(self, client):
        assert client.post("/resumes/build", json={"jobs": [{}] * 11}).status_code == 422
        assert client.post("/resumes/build", json={"name": "x" * 121}).status_code == 422
        assert client.post("/resumes/build", json={"projects": [{}] * 11}).status_code == 422
        assert client.post("/resumes/build", json={"awards": [{}] * 11}).status_code == 422
        assert client.post("/resumes/build?format=exe", json={}).status_code == 422

    def test_markup_is_shown_as_text(self, client):
        response = client.post("/resumes/build", json={"name": "<b>Morgan</b> & Co"})
        assert "<b>Morgan</b> & Co" in _pdf_text(response.content)

    def test_logs_have_no_answers(self, client, caplog):
        caplog.set_level("INFO")
        client.post("/resumes/build?format=pdf", json=FULL)
        assert "resume_build status=ok format=pdf" in caplog.text
        for secret in ("Morgan", "morgan@example.com", "555", "Example Market"):
            assert secret not in caplog.text


def test_site_can_read_the_file_name(client):
    response = client.post("/resumes/build", json=FULL,
                           headers={"Origin": "http://localhost:5173"})
    assert "content-disposition" in response.headers["access-control-expose-headers"].lower()
