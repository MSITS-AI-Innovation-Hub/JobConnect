"""
Tests for the POST /resumes/parse endpoint.
"""

import io
import logging
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from jobconnect.api import routes
from jobconnect.api.app import app
from jobconnect.api.schemas import CandidateProfile
from jobconnect.config import settings
from jobconnect.resumes.bedrock_parser import FALLBACK_WARNING, BedrockLLMParser

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"
SAMPLE_TEXT = (FIXTURES_DIR / "sample_resume.txt").read_text()

client = TestClient(app)


def _upload(filename: str, data: bytes):
    return client.post("/resumes/parse", files={"file": (filename, data)})


def _pdf(text: str = "") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_textbox(page.rect + (36, 36, -36, -36), text, fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


def _docx(text: str) -> bytes:
    doc = Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


def _error(response) -> str:
    return response.json()["detail"]["code"]


class TestSuccessfulParse:
    """Valid uploads return a parsed profile."""

    @pytest.mark.parametrize(
        "filename, data",
        [
            ("resume.txt", SAMPLE_TEXT.encode()),
            ("resume.pdf", _pdf(SAMPLE_TEXT)),
            ("resume.docx", _docx(SAMPLE_TEXT)),
            ("RESUME.PDF", _pdf(SAMPLE_TEXT)),
        ],
    )
    def test_each_format_returns_profile(self, filename, data):
        """TXT, PDF, and DOCX uploads all produce the same core profile."""
        response = _upload(filename, data)

        assert response.status_code == 200
        body = response.json()
        profile = body["profile"]
        assert {"Python", "SQL", "Tableau"} <= set(profile["skills"])
        assert profile["education"][0]["degree"] == "Bachelor of Science"
        assert [e["company"] for e in profile["experience"]] == [
            "ABC Corporation",
            "XYZ Tech Solutions",
        ]
        assert body["extracted_text_length"] > 1000
        assert body["processing_time_ms"] >= 0

    def test_extraction_warnings_included(self):
        """A PDF with very little text is parsed but carries an OCR warning."""
        response = _upload("resume.pdf", _pdf("Jane Doe"))

        assert response.status_code == 200
        assert any("OCR" in w for w in response.json()["profile"]["warnings"])


class TestRejectedUploads:
    """Invalid uploads get a clear status code and error code."""

    def test_unsupported_extension(self):
        response = _upload("resume.xyz", b"hello")

        assert response.status_code == 415
        assert _error(response) == "unsupported_file_type"

    def test_legacy_doc_rejected_with_hint(self):
        response = _upload("resume.doc", b"\xd0\xcf\x11\xe0")

        assert response.status_code == 415
        assert ".docx" in response.json()["detail"]["message"]

    def test_missing_extension(self):
        response = _upload("resume", b"hello")

        assert response.status_code == 415

    def test_empty_file(self):
        response = _upload("resume.txt", b"")

        assert response.status_code == 422
        assert _error(response) == "empty_file"

    def test_whitespace_only_file(self):
        response = _upload("resume.txt", b"   \n\n  ")

        assert response.status_code == 422
        assert _error(response) == "empty_file"

    def test_file_too_large(self, monkeypatch):
        monkeypatch.setattr(settings, "max_resume_size_mb", 0)
        response = _upload("resume.txt", b"x")

        assert response.status_code == 413
        assert _error(response) == "file_too_large"

    def test_oversized_request_rejected_before_reading(self):
        data = b"x" * ((settings.max_resume_size_mb + 2) * 1024 * 1024)
        response = _upload("resume.txt", data)

        assert response.status_code == 413
        assert _error(response) == "request_too_large"

    def test_body_without_length_is_counted(self):
        from jobconnect.api.app import RequestSizeLimit

        sent = []

        async def app(scope, receive, send):
            while (await receive()).get("more_body"):
                pass

        async def receive():
            return {"type": "http.request", "body": b"x" * 10, "more_body": True}

        async def send(message):
            sent.append(message)

        import asyncio

        scope = {"type": "http", "headers": []}
        asyncio.run(RequestSizeLimit(app, max_bytes=25)(scope, receive, send))
        assert sent[0]["status"] == 413

    def test_content_mismatch(self):
        """A text file renamed to .pdf is rejected before parsing."""
        response = _upload("resume.pdf", b"Just plain text, not a PDF")

        assert response.status_code == 415
        assert _error(response) == "content_mismatch"

    def test_binary_renamed_to_txt(self):
        response = _upload("resume.txt", b"\x00\x01\x02binary")

        assert response.status_code == 415
        assert _error(response) == "content_mismatch"

    def test_corrupt_pdf(self):
        response = _upload("resume.pdf", b"%PDF-1.4 truncated garbage")

        assert response.status_code == 422
        assert _error(response) == "unreadable_file"

    def test_scanned_pdf_needs_ocr(self):
        response = _upload("resume.pdf", _pdf())

        assert response.status_code == 422
        assert _error(response) == "ocr_required"

    def test_missing_file_field(self):
        response = client.post("/resumes/parse")

        assert response.status_code == 422

    def test_llm_parser_failure_still_parses(self, monkeypatch):
        class BrokenClient:
            def converse(self, **kwargs):
                raise RuntimeError("Bedrock unavailable")

        parser = BedrockLLMParser(region="us-east-1", client=BrokenClient())
        monkeypatch.setattr(routes, "get_parser", lambda: parser)
        response = _upload("resume.txt", SAMPLE_TEXT.encode())

        assert response.status_code == 200
        profile = response.json()["profile"]
        assert profile["skills"]
        assert profile["warnings"][-1] == FALLBACK_WARNING


class TestPrivacy:
    """Uploads must not leak resume content or filenames into logs."""

    def test_logs_exclude_filename_and_content(self, caplog):
        caplog.set_level(logging.INFO, logger="jobconnect.api")
        _upload("Jane_Doe_Resume.txt", SAMPLE_TEXT.encode())
        _upload("Jane_Doe_Resume.xyz", b"secret")

        log_text = " ".join(r.getMessage() for r in caplog.records)
        assert "resume_parse status=ok" in log_text
        assert "Jane" not in log_text
        assert "jane.doe@email.com" not in log_text
        assert "secret" not in log_text

    def test_unknown_file_type_is_not_logged(self, caplog):
        caplog.set_level(logging.INFO, logger="jobconnect.api")
        _upload("cv.jane doe 601-555-0100", b"secret")

        log_text = " ".join(r.getMessage() for r in caplog.records)
        assert "type=other" in log_text and "601-555-0100" not in log_text


class TestUploadVariants:
    def test_uppercase_allowed_types_setting(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_resume_types", "PDF,DOCX,TXT")
        assert _upload("resume.txt", SAMPLE_TEXT.encode()).status_code == 200

    def test_notepad_unicode_text_file(self):
        response = _upload("resume.txt", SAMPLE_TEXT.encode("utf-16"))
        assert response.status_code == 200
        assert "Python" in response.json()["profile"]["skills"]


def test_endpoint_listed_in_openapi_docs():
    """The endpoint and its error codes appear in the generated API docs."""
    spec = client.get("/openapi.json").json()
    responses = spec["paths"]["/resumes/parse"]["post"]["responses"]

    assert {"200", "413", "415", "422"} <= set(responses)


class TestTwoColumnRouting:
    """Two-column PDFs reach the AI reader with page pictures; others go as text only."""

    class Recorder(BedrockLLMParser):
        def __init__(self):
            super().__init__(region="us-east-1", client=object())
            self.images = "not called"

        def parse(self, text, page_images=None):
            self.images = page_images
            return CandidateProfile(skills=["Scheduling"])

    def _upload_with(self, monkeypatch, data):
        parser = self.Recorder()
        monkeypatch.setattr(routes, "get_parser", lambda: parser)
        response = _upload("resume.pdf", data)
        assert response.status_code == 200
        return parser.images

    def test_two_column_pdf_sends_pictures(self, monkeypatch):
        from tests.test_layout import _two_column

        images = self._upload_with(monkeypatch, _two_column(contact=True))
        assert len(images) == 1 and images[0].startswith(b"\x89PNG")

    def test_one_column_pdf_is_text_only(self, monkeypatch):
        from tests.test_layout import _one_column

        assert self._upload_with(monkeypatch, _one_column()) is None

    def test_rule_based_parser_never_gets_pictures(self, monkeypatch):
        from tests.test_layout import _two_column

        calls = []
        monkeypatch.setattr(routes, "page_images", lambda data: calls.append(1) or [])
        response = _upload("resume.pdf", _two_column())
        assert response.status_code == 200
        assert calls == []  # pictures are only made for parsers that can use them

    def test_picture_failure_still_parses_the_text(self, monkeypatch):
        from tests.test_layout import _two_column

        def broken(data):
            raise MemoryError

        monkeypatch.setattr(routes, "page_images", broken)
        assert self._upload_with(monkeypatch, _two_column()) is None

