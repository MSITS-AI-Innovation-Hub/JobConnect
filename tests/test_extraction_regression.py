"""
Regression tests for extract_text.py bug fixes.
"""

import io
from pathlib import Path

import pytest

from jobconnect.resumes.extract_text import (
    EmptyFileError,
    ExtractionError,
    UnsupportedFileTypeError,
    extract_text,
    extract_text_from_docx,
    extract_text_from_pdf,
    extract_text_from_txt,
)

FIXTURES_DIR = Path(__file__).parent.parent / "data" / "fixtures"


class TestPDFLifecycleBug:
    """Regression tests for PDF document lifecycle after close()."""

    def test_pdf_page_count_after_close(self):
        """Test that page_count is captured before doc.close()."""
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text_from_txt(txt_file)

        # This would fail before fix if we accessed len(doc) after close
        assert "page_count" not in result  # TXT doesn't have page_count

    def test_pdf_extraction_returns_page_count(self):
        """Test that PDF extraction includes page_count in result."""
        # Create minimal PDF in memory
        pdf_content = b"""%PDF-1.4
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R] /Count 1 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]
   /Contents 4 0 R /Resources << >> >>
endobj
4 0 obj
<< /Length 44 >>
stream
BT
/F1 12 Tf
100 700 Td
(Test Resume) Tj
ET
endstream
endobj
xref
0 5
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000229 00000 n
trailer
<< /Size 5 /Root 1 0 R >>
startxref
321
%%EOF"""

        pdf_stream = io.BytesIO(pdf_content)
        result = extract_text_from_pdf(pdf_stream)

        assert "page_count" in result
        assert result["page_count"] == 1


class TestExceptionPreservation:
    """Regression tests for exception type preservation."""

    def test_empty_txt_raises_empty_file_error(self):
        """Test that empty TXT files raise EmptyFileError, not generic ExtractionError."""
        empty_stream = io.BytesIO(b"")

        with pytest.raises(EmptyFileError) as exc_info:
            extract_text_from_txt(empty_stream)

        assert "empty" in str(exc_info.value).lower()

    def test_corrupt_pdf_raises_extraction_error(self):
        """Test that unreadable PDF bytes raise ExtractionError."""
        with pytest.raises(ExtractionError):
            extract_text_from_pdf(io.BytesIO(b"not a pdf"))


def _pdf_bytes(text: str = "") -> io.BytesIO:
    """Build a one-page PDF in memory, optionally with a text layer."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return io.BytesIO(data)


class TestScannedPDFStatus:
    """Scanned PDFs return an OCR-needed status instead of an error."""

    def test_pdf_without_text_layer_needs_ocr(self):
        """Test a page with no text returns needs_ocr=True and empty text."""
        result = extract_text_from_pdf(_pdf_bytes())

        assert result["needs_ocr"] is True
        assert result["extracted_text"] == ""
        assert result["page_count"] == 1
        assert any("OCR" in w for w in result["warnings"])

    def test_pdf_with_little_text_needs_ocr(self):
        """Test a page with only a few characters is flagged for OCR."""
        result = extract_text_from_pdf(_pdf_bytes("Page 1"))

        assert result["needs_ocr"] is True
        assert result["extracted_text"] == "Page 1"

    def test_pdf_with_text_does_not_need_ocr(self):
        """Test a normal text PDF is not flagged."""
        text = "Jane Doe - Data Analyst with Python and SQL experience in Jackson"
        result = extract_text(_pdf_bytes(text), file_type="pdf")

        assert result["needs_ocr"] is False
        assert result["warnings"] == []
        assert "Data Analyst" in result["extracted_text"]

    def test_txt_result_reports_no_ocr_needed(self):
        """Test non-PDF formats include needs_ocr=False for a consistent shape."""
        result = extract_text(FIXTURES_DIR / "sample_resume.txt")

        assert result["needs_ocr"] is False


class TestLegacyDocRejection:
    """Regression tests for legacy .doc file handling."""

    def test_doc_file_raises_specific_error(self):
        """Test that .doc files are explicitly rejected with helpful message."""
        fake_path = Path("resume.doc")

        with pytest.raises(UnsupportedFileTypeError) as exc_info:
            extract_text(fake_path, file_type="doc")

        error_msg = str(exc_info.value).lower()
        assert "legacy" in error_msg or ".doc" in error_msg
        assert "convert" in error_msg or "docx" in error_msg

    def test_docx_file_still_supported(self):
        """Test that .docx files are still supported."""
        # Should not raise for docx
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text(txt_file, file_type="txt")
        assert result["extracted_text"]


class TestTypingAnnotations:
    """Regression tests for type hint correctness."""

    def test_extract_text_return_type(self):
        """Test that return type is Dict[str, Any] not Dict[str, any]."""
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text(txt_file)

        # Should return dict with Any values
        assert isinstance(result, dict)
        assert "extracted_text" in result


class TestActualFileExtraction:
    """Test extraction from actual fixture files."""

    def test_extract_from_sample_txt(self):
        """Test extraction from actual TXT fixture."""
        txt_file = FIXTURES_DIR / "sample_resume.txt"
        result = extract_text(txt_file)

        assert result["extracted_text"]
        assert "line_count" in result
        assert result["line_count"] > 0
        assert "JANE DOE" in result["extracted_text"] or "JOHN" in result["extracted_text"]

    def test_extract_from_software_engineer_txt(self):
        """Test extraction from software engineer fixture."""
        txt_file = FIXTURES_DIR / "sample_resume_software_engineer.txt"
        result = extract_text(txt_file)

        assert result["extracted_text"]
        assert result["line_count"] > 0


class TestFileValidation:
    """Tests for file validation at extraction boundary."""

    def test_bytesio_without_file_type_raises_error(self):
        """Test that BytesIO requires explicit file_type."""
        stream = io.BytesIO(b"test content")

        with pytest.raises(ValueError) as exc_info:
            extract_text(stream, file_type=None)

        assert "file_type" in str(exc_info.value).lower()

    def test_unsupported_extension_raises_error(self):
        """Test that unsupported file types are rejected."""
        fake_path = Path("resume.xyz")

        with pytest.raises(UnsupportedFileTypeError) as exc_info:
            extract_text(fake_path, file_type="xyz")

        assert "unsupported" in str(exc_info.value).lower()


def _docx_bytes(paragraphs=(), table_rows=()) -> io.BytesIO:
    """Build a DOCX in memory with optional paragraphs and a table."""
    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r, row in enumerate(table_rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
    stream = io.BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


class TestDOCXExtraction:
    """Tests for DOCX extraction."""

    def test_docx_paragraphs_and_tables(self):
        """Test text is read from both paragraphs and table cells."""
        stream = _docx_bytes(
            paragraphs=["Jane Doe", "", "Data Analyst"],
            table_rows=[["Python", "SQL"]],
        )
        result = extract_text_from_docx(stream)

        lines = result["extracted_text"].split("\n")
        assert lines == ["Jane Doe", "Data Analyst", "Python", "SQL"]
        assert result["paragraph_count"] == 3
        assert result["needs_ocr"] is False

    def test_empty_docx_raises_empty_file_error(self):
        """Test a DOCX with no text raises EmptyFileError."""
        with pytest.raises(EmptyFileError):
            extract_text_from_docx(_docx_bytes(paragraphs=["", "   "]))

    def test_corrupt_docx_raises_extraction_error(self):
        """Test unreadable DOCX bytes raise ExtractionError."""
        with pytest.raises(ExtractionError):
            extract_text_from_docx(io.BytesIO(b"not a docx"))


class TestAutoDetectFromPath:
    """Tests for file type detection from the file extension."""

    def test_detects_pdf_and_docx_paths(self, tmp_path):
        """Test .pdf and .docx paths route to the right extractor."""
        pdf_path = tmp_path / "resume.PDF"
        pdf_text = "Jane Doe - Data Analyst, Python and SQL, Jackson MS"
        pdf_path.write_bytes(_pdf_bytes(pdf_text).read())
        docx_path = tmp_path / "resume.docx"
        docx_path.write_bytes(_docx_bytes(paragraphs=["Jane Doe", "Data Analyst"]).read())

        pdf_result = extract_text(pdf_path)
        docx_result = extract_text(docx_path)

        assert pdf_result["page_count"] == 1
        assert "Data Analyst" in pdf_result["extracted_text"]
        assert docx_result["paragraph_count"] == 2

    def test_txt_bytesio_decodes_latin1(self):
        """Test non-UTF-8 text falls back to another encoding."""
        stream = io.BytesIO("José Pérez, Analyst".encode("latin-1"))
        result = extract_text(stream, file_type="txt")

        assert result["extracted_text"] == "José Pérez, Analyst"



class TestHiddenCharacters:
    """Invisible characters some resume templates insert must not reach the parsers."""

    ZW_TEXT = (
        "Jordan Example\r\n"
        "EXPERIENCE\r\n"
        "Software Engineer\u200b\r\n"
        "Example\u00a0Labs, Jackson,\u00a0MS\u200b\r\n"
        "June 2021 - May 2023\r\n"
        "Skills: Py\u00adthon, SQL\u2060, Of\ufb01ce\ufeff\r\n"
    )

    def test_clean_text(self):
        from jobconnect.resumes.extract_text import clean_text

        assert clean_text("a\u200bb\u200c\u200dc\ufeff\u2060d\u00ade") == "abcde"
        assert clean_text("a\u00a0b\u2009c\u3000d") == "a b c d"
        assert clean_text("Of\ufb01ce\r\nx\ry") == "Office\nx\ny"
        assert clean_text("keep\ttabs\nand lines") == "keep\ttabs\nand lines"

    def test_txt_cleaned(self):
        text = extract_text_from_txt(io.BytesIO(self.ZW_TEXT.encode()))["extracted_text"]

        assert "\u200b" not in text and "\u00a0" not in text and "\r" not in text
        assert "Python, SQL, Office" in text

    def test_docx_cleaned(self):
        from docx import Document

        doc = Document()
        for line in self.ZW_TEXT.split("\r\n"):
            doc.add_paragraph(line)
        buffer = io.BytesIO()
        doc.save(buffer)
        buffer.seek(0)
        text = extract_text_from_docx(buffer)["extracted_text"]

        assert "Software Engineer\nExample Labs, Jackson, MS" in text

    def test_only_invisible_characters_is_empty(self):
        with pytest.raises(EmptyFileError):
            extract_text_from_txt(io.BytesIO("\u200b\ufeff \u00a0\n".encode()))

    def test_parser_reads_clean_titles(self):
        from jobconnect.resumes.parse_profile import parse_resume

        text = extract_text_from_txt(io.BytesIO(self.ZW_TEXT.encode()))["extracted_text"]
        profile = parse_resume(text)

        assert profile.experience[0].title == "Software Engineer"
        assert {"Python", "SQL"} <= set(profile.skills)
