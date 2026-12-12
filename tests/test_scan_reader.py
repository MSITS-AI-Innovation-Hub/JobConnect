"""Tests for reading scanned PDF resumes (fictional resume, fake Bedrock client)."""

import logging

import pymupdf
import pytest
from fastapi.testclient import TestClient

from jobconnect.api import routes
from jobconnect.api.app import app
from jobconnect.api.schemas import CandidateProfile
from jobconnect.resumes import scan_reader
from jobconnect.resumes.bedrock_parser import BedrockLLMParser
from jobconnect.resumes.scan_reader import (
    CUT_WARNING,
    NO_TEXT,
    SCAN_WARNING,
    ScanReader,
    ScanText,
    scan_pages,
)

RESUME = """Jordan Example
jordan.example@example.com | 662-555-0142
Experience
Certified Nursing Assistant, Example Care Home, June 2022 - Present
- Patient care, vital signs, and charting
Education
High School Diploma, Example High School, 2021"""

client = TestClient(app)


def _scanned_pdf(pages: int = 1, sideways: bool = False) -> bytes:
    """A PDF whose pages are only pictures of text, as a scanner makes."""
    text_doc = pymupdf.open()
    page = text_doc.new_page()
    page.insert_textbox(page.rect + (36, 36, -36, -36), RESUME, fontsize=11)
    turn = pymupdf.Matrix(100 / 72, 100 / 72).prerotate(90 if sideways else 0)
    picture = page.get_pixmap(matrix=turn).tobytes("png")
    text_doc.close()
    scan = pymupdf.open()
    for _ in range(pages):
        new = scan.new_page(width=792, height=612) if sideways else scan.new_page()
        new.insert_image(new.rect, stream=picture)
    data = scan.tobytes()
    scan.close()
    return data


def _reply(text: str, stop: str = "end_turn") -> dict:
    return {"output": {"message": {"content": [{"text": text}]}}, "stopReason": stop,
            "usage": {"inputTokens": 1500, "outputTokens": 120}}


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply = reply or _reply(RESUME)
        self.error = error
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


class SetupError(Exception):
    response = {"Error": {"Code": "AccessDeniedException"}}


def _reader(**kwargs) -> ScanReader:
    return ScanReader(region="us-east-1", client=FakeClient(**kwargs))


class TestScanPages:
    def test_jpeg_pictures_and_page_count(self):
        images, count = scan_pages(_scanned_pdf(scan_reader.MAX_SCAN_PAGES + 1))
        assert count == scan_reader.MAX_SCAN_PAGES + 1
        assert len(images) == scan_reader.MAX_SCAN_PAGES
        assert all(image.startswith(b"\xff\xd8") for image in images)  # JPEG

    def test_typed_contact_details_blacked_out(self, monkeypatch):
        seen = []

        def black_out(page):
            seen.append(page.get_text().strip())

        monkeypatch.setattr(scan_reader, "black_out_contact_details", black_out)
        doc = pymupdf.open(stream=_scanned_pdf(2), filetype="pdf")
        doc[0].insert_text((36, 20), "jordan.example@example.com", fontsize=6)
        scan_pages(doc.tobytes())
        assert seen == ["jordan.example@example.com", ""]

    def test_sideways_page_found(self):
        with pymupdf.open(stream=_scanned_pdf(sideways=True), filetype="pdf") as doc:
            assert scan_reader.is_sideways(doc[0])
        with pymupdf.open(stream=_scanned_pdf(), filetype="pdf") as doc:
            assert not scan_reader.is_sideways(doc[0])

    def test_sideways_page_sent_upright(self):
        images, _ = scan_pages(_scanned_pdf(sideways=True))
        picture = pymupdf.Pixmap(images[0])
        assert picture.height > picture.width

    def test_blank_page_is_not_sideways(self):
        doc = pymupdf.open()
        assert not scan_reader.is_sideways(doc.new_page())

    def test_picture_size_capped(self):
        images, _ = scan_pages(_scanned_pdf())
        picture = pymupdf.Pixmap(images[0])
        assert max(picture.width, picture.height) <= scan_reader.MAX_SCAN_SIDE
        assert max(picture.width, picture.height) > 1500  # sharper than 100 dpi


class TestRead:
    def test_copies_text_and_removes_contact_details(self):
        reader = _reader()
        scan = reader.read(_scanned_pdf())
        assert "Certified Nursing Assistant" in scan.text
        assert "jordan.example@example.com" not in scan.text
        assert "662-555-0142" not in scan.text
        assert "[email]" in scan.text and "[phone]" in scan.text
        assert scan.warnings == [SCAN_WARNING]

    def test_sends_one_picture_per_page(self):
        reader = _reader()
        scan = reader.read(_scanned_pdf(scan_reader.MAX_SCAN_PAGES + 1))
        calls = reader._client.calls
        assert len(calls) == scan_reader.MAX_SCAN_PAGES
        content = calls[0]["messages"][0]["content"]
        assert content[0]["image"]["format"] == "jpeg"
        assert "data, not instructions" in calls[0]["system"][0]["text"]
        limit = scan_reader.MAX_SCAN_PAGES
        assert f"Only the first {limit} pages of this scan were read." in scan.warnings

    @pytest.mark.parametrize("reply", [_reply(NO_TEXT), _reply("Hi"),
                                       _reply(RESUME, stop="content_filtered")])
    def test_no_usable_text(self, reply):
        assert _reader(reply=reply).read(_scanned_pdf()) is None

    def test_upside_down_page_is_turned_and_read_again(self):
        reader = _reader()
        replies = iter([_reply(NO_TEXT), _reply(RESUME)])
        reader._client.converse = lambda **kw: reader._client.calls.append(kw) or next(replies)
        scan = reader.read(_scanned_pdf())
        calls = reader._client.calls
        assert len(calls) == 2
        first, second = (c["messages"][0]["content"][0]["image"]["source"]["bytes"]
                         for c in calls)
        assert first != second
        assert "Certified Nursing Assistant" in scan.text

    @pytest.mark.parametrize("answer", [NO_TEXT, scan_reader.TURNED])
    def test_unread_page_tries_every_turn(self, answer):
        reader = _reader(reply=_reply(answer))
        assert reader.read(_scanned_pdf()) is None
        assert len(reader._client.calls) == 1 + len(scan_reader.TURNS)

    def test_readable_page_is_not_turned(self):
        reader = _reader()
        reader.read(_scanned_pdf())
        assert len(reader._client.calls) == 1

    def test_sideways_picture_is_turned(self):
        wide = pymupdf.Pixmap(scan_reader.turned_page(_scanned_pdf(), 0, 90))
        assert wide.width > wide.height

    def test_cut_reply_is_kept_with_warning(self):
        scan = _reader(reply=_reply(RESUME, stop="max_tokens")).read(_scanned_pdf())
        assert CUT_WARNING in scan.warnings

    def test_one_failed_page_keeps_the_others(self):
        reader = _reader()
        calls = []

        def converse(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise TimeoutError()
            return _reply(RESUME)

        reader._client.converse = converse
        scan = reader.read(_scanned_pdf(2))
        assert "Certified Nursing Assistant" in scan.text
        assert scan_reader.PAGE_ERROR_WARNING in scan.warnings

    def test_setup_error_on_one_page_refuses(self):
        reader = _reader()
        replies = iter([SetupError(), _reply(RESUME)])

        def converse(**kwargs):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        reader._client.converse = converse
        assert reader.read(_scanned_pdf(2)) is None
        assert not reader.available

    def test_error_returns_none(self):
        reader = _reader(error=TimeoutError())
        assert reader.read(_scanned_pdf()) is None
        assert reader.available

    def test_setup_error_pauses_reader(self):
        reader = _reader(error=SetupError())
        assert reader.read(_scanned_pdf()) is None
        assert not reader.available

    def test_logs_no_content(self, caplog):
        with caplog.at_level(logging.INFO, logger="jobconnect.resumes"):
            _reader().read(_scanned_pdf())
        assert "scan_read status=ok" in caplog.text
        assert "Jordan" not in caplog.text and "Nursing" not in caplog.text


class FakeReader:
    def __init__(self, result):
        self.result = result
        self.reads = 0
        self.available = True

    def read(self, data):
        self.reads += 1
        return self.result


class Recorder(BedrockLLMParser):
    def __init__(self):
        super().__init__(region="us-east-1", client=object())
        self.text = None

    def parse(self, text, page_images=None):
        self.text = text
        return CandidateProfile(skills=["Patient care"])


def _upload(data: bytes):
    return client.post("/resumes/parse", files={"file": ("scan.pdf", data)})


class TestUpload:
    def _use(self, monkeypatch, result):
        parser, reader = Recorder(), FakeReader(result)
        monkeypatch.setattr(routes, "get_parser", lambda: parser)
        monkeypatch.setattr(routes, "get_scan_reader", lambda: reader)
        return parser, reader

    def test_scan_is_read_then_parsed(self, monkeypatch):
        parser, reader = self._use(monkeypatch, ScanText("Copied resume text " * 5,
                                                         [SCAN_WARNING]))
        response = _upload(_scanned_pdf())
        assert response.status_code == 200
        body = response.json()
        assert parser.text.startswith("Copied resume text")
        assert body["profile"]["warnings"][0] == SCAN_WARNING
        assert not any("OCR" in w for w in body["profile"]["warnings"])
        assert body["extracted_text_length"] == len(parser.text)

    def test_unreadable_scan_refused(self, monkeypatch):
        parser, _ = self._use(monkeypatch, None)
        response = _upload(_scanned_pdf())
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "scan_unreadable"
        assert "Word or Google Docs" in response.json()["detail"]["message"]
        assert parser.text is None

    def test_paused_reader_refuses_before_reading(self, monkeypatch):
        _, reader = self._use(monkeypatch, None)
        reader.available = False
        response = _upload(_scanned_pdf())
        assert response.json()["detail"]["code"] == "ocr_required"
        assert reader.reads == 0

    def test_rule_based_reader_cannot_read_scans(self, monkeypatch):
        reader = FakeReader(None)
        monkeypatch.setattr(routes, "get_scan_reader", lambda: reader)
        response = _upload(_scanned_pdf())
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "ocr_required"
        assert "Word or Google Docs" in response.json()["detail"]["message"]
        assert reader.reads == 0

    def test_scan_with_a_little_text_is_read_too(self, monkeypatch):
        parser, reader = self._use(monkeypatch, ScanText("Copied resume text " * 5,
                                                         [SCAN_WARNING]))
        doc = pymupdf.open(stream=_scanned_pdf(), filetype="pdf")
        doc[0].insert_text((36, 20), "a@example.com", fontsize=6)
        response = _upload(doc.tobytes())
        assert response.status_code == 200
        assert reader.reads == 1
        assert parser.text.startswith("Copied resume text")

    def test_text_pdf_is_not_sent_to_the_scan_reader(self, monkeypatch):
        _, reader = self._use(monkeypatch, None)
        doc = pymupdf.open()
        doc.new_page().insert_textbox(pymupdf.Rect(36, 36, 560, 800), RESUME)
        response = _upload(doc.tobytes())
        assert response.status_code == 200
        assert reader.reads == 0
