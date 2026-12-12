"""
Text extraction from resume files (PDF, DOCX, TXT).
"""

import codecs
import io
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Union

import pymupdf  # PyMuPDF
from docx import Document

from jobconnect.resumes.layout import is_multi_column

# PDFs with less text than this are flagged as possibly scanned
MIN_PDF_TEXT_CHARS = 50

# Invisible characters that some resume templates insert (zero-width spaces and joiners,
# word joiner, byte order mark, soft hyphen). They split words for the parser's patterns.
_INVISIBLE_RE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
# Spaces other than the plain space and tab (no-break, thin, ideographic, ...)
_ODD_SPACE_RE = re.compile(r"[^\S\n\t ]")


def clean_text(text: str) -> str:
    r"""
    Normalize extracted text so the parsers see plain characters.

    Removes invisible characters, turns unusual spaces into plain spaces, splits ligatures
    such as "\ufb01" into "fi" (Unicode NFKC), and uses "\n" for line breaks.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFKC", _INVISIBLE_RE.sub("", text))
    return _ODD_SPACE_RE.sub(" ", text)


class ExtractionError(Exception):
    """Base exception for text extraction errors."""

    pass


class UnsupportedFileTypeError(ExtractionError):
    """Raised when file type is not supported."""

    pass


class EmptyFileError(ExtractionError):
    """Raised when file contains no extractable text."""

    pass


def extract_text_from_pdf(file_path: Union[str, Path, io.BytesIO]) -> Dict[str, Any]:
    """
    Extract text from PDF file using PyMuPDF.

    Args:
        file_path: Path to PDF file or BytesIO object

    Returns:
        Dictionary with extracted_text, page_count, needs_ocr, multi_column (a page is laid
        out in columns, see layout.py), and warnings.
        A scanned PDF with no text layer returns empty text and needs_ocr=True.

    Raises:
        EmptyFileError: If the PDF has no pages
        ExtractionError: If the PDF cannot be read
    """
    warnings = []

    try:
        source = (dict(stream=file_path, filetype="pdf") if isinstance(file_path, io.BytesIO)
                  else dict(filename=file_path))
        # The with block closes the document even when reading a page fails
        with pymupdf.open(**source) as doc:
            page_count = len(doc)
            text_parts = [page.get_text() for page in doc]
            multi_column = is_multi_column(doc)

        if page_count == 0:
            raise EmptyFileError("PDF has no pages")

        # Combine all pages
        extracted_text = clean_text("\n\n".join(text_parts)).strip()

        # Pages with little or no text layer are likely scanned images. Report an
        # OCR-needed status instead of failing, so callers can tell the user why.
        needs_ocr = len(extracted_text) < MIN_PDF_TEXT_CHARS
        if not extracted_text:
            warnings.append("No text layer found. This is likely a scanned PDF requiring OCR.")
        elif needs_ocr:
            warnings.append(
                "Very little text extracted. This may be a scanned PDF requiring OCR."
            )

        return {
            "extracted_text": extracted_text,
            "page_count": page_count,
            "needs_ocr": needs_ocr,
            "multi_column": multi_column,
            "warnings": warnings,
        }

    except pymupdf.FileDataError as e:
        raise ExtractionError(f"Invalid or corrupted PDF file: {e}")
    except Exception as e:
        if isinstance(e, (EmptyFileError, ExtractionError)):
            raise
        raise ExtractionError(f"Error extracting text from PDF: {e}")


def extract_text_from_docx(file_path: Union[str, Path, io.BytesIO]) -> Dict[str, Any]:
    """
    Extract text from DOCX file using python-docx.

    Args:
        file_path: Path to DOCX file or BytesIO object

    Returns:
        Dictionary with extracted_text, paragraph_count, and warnings

    Raises:
        ExtractionError: If DOCX cannot be read or is empty
    """
    warnings = []

    try:
        # Open DOCX
        doc = Document(file_path)

        # Paragraphs and tables in reading order (a job laid out in a table stays under
        # its section heading)
        text_parts = list(_docx_texts(doc))

        extracted_text = clean_text("\n".join(text_parts)).strip()

        if not extracted_text:
            raise EmptyFileError("No text could be extracted from DOCX")

        return {
            "extracted_text": extracted_text,
            "paragraph_count": len(doc.paragraphs),
            "needs_ocr": False,
            "warnings": warnings,
        }

    except Exception as e:
        if isinstance(e, (EmptyFileError, ExtractionError)):
            raise
        raise ExtractionError(f"Error extracting text from DOCX: {e}")


def decode_text(content: bytes) -> str:
    """
    Decode a text file: UTF-8 or UTF-16 with a byte order mark (Notepad's "Unicode"), else
    UTF-8, then Windows-1252 (curly quotes and dashes from Word), then Latin-1, which
    accepts any bytes.
    """
    if content.startswith(codecs.BOM_UTF8):
        return content[len(codecs.BOM_UTF8):].decode("utf-8", errors="replace")
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", errors="replace")
    for encoding in ("utf-8", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1")


def _docx_texts(container, seen=None):
    """Non-empty paragraph texts of a document or table cell, tables included, in order."""
    from docx.table import Table

    seen = set() if seen is None else seen
    for item in container.iter_inner_content():
        if isinstance(item, Table):
            for row in item.rows:
                for cell in row.cells:
                    # A merged cell is returned once per grid column it spans. The elements
                    # themselves are kept (not their ids), so an id is never reused.
                    if cell._tc in seen:
                        continue
                    seen.add(cell._tc)
                    yield from _docx_texts(cell, seen)
        elif item.text.strip():
            yield item.text


def extract_text_from_txt(file_path: Union[str, Path, io.BytesIO]) -> Dict[str, Any]:
    """
    Extract text from plain text file.

    Args:
        file_path: Path to TXT file or BytesIO object

    Returns:
        Dictionary with extracted_text, line_count, and warnings

    Raises:
        ExtractionError: If TXT cannot be read or is empty
    """
    warnings = []

    try:
        if isinstance(file_path, io.BytesIO):
            file_path.seek(0)
            content = file_path.read()
        else:
            content = Path(file_path).read_bytes()
        extracted_text = decode_text(content)

        extracted_text = clean_text(extracted_text).strip()

        if not extracted_text:
            raise EmptyFileError("Text file is empty")

        line_count = len([line for line in extracted_text.split("\n") if line.strip()])

        return {
            "extracted_text": extracted_text,
            "line_count": line_count,
            "needs_ocr": False,
            "warnings": warnings,
        }

    except Exception as e:
        if isinstance(e, (EmptyFileError, ExtractionError)):
            raise
        raise ExtractionError(f"Error reading text file: {e}")


def extract_text(
    file_path: Union[str, Path, io.BytesIO], file_type: str = None
) -> Dict[str, Any]:
    """
    Extract text from resume file. Auto-detects file type if not provided.

    Args:
        file_path: Path to file or BytesIO object
        file_type: File extension (pdf, docx, txt). Auto-detected if None.

    Returns:
        Dictionary with extracted_text, needs_ocr, warnings, and format metadata

    Raises:
        UnsupportedFileTypeError: If file type is not supported
        ExtractionError: If extraction fails
    """
    # Determine file type
    if file_type is None:
        if isinstance(file_path, io.BytesIO):
            raise ValueError("file_type must be provided for BytesIO objects")
        file_type = Path(file_path).suffix.lower().lstrip(".")

    # Normalize file type
    file_type = file_type.lower()

    # Extract based on file type
    if file_type == "pdf":
        return extract_text_from_pdf(file_path)
    elif file_type == "docx":
        return extract_text_from_docx(file_path)
    elif file_type in ["txt", "text"]:
        return extract_text_from_txt(file_path)
    elif file_type == "doc":
        raise UnsupportedFileTypeError(
            "Legacy .doc format is not supported. Please convert to .docx"
        )
    else:
        raise UnsupportedFileTypeError(
            f"Unsupported file type: {file_type}. Supported types: pdf, docx, txt"
        )
