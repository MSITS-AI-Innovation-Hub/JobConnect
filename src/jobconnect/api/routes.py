"""
API routes for resume parsing.

Uploaded files are processed in memory and never written to disk or logged. Signed-in
users can also store a resume through the /me routes (account_routes.py).
"""

import codecs
import io
import logging
import time
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import NoReturn, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile

from jobconnect.api.schemas import (
    CandidateProfile,
    ErrorResponse,
    ResumeParseResponse,
    trim_to_limits,
)
from jobconnect.config import settings
from jobconnect.resumes.extract_text import (
    EmptyFileError,
    ExtractionError,
    UnsupportedFileTypeError,
    extract_text,
)
from jobconnect.resumes.layout import page_images
from jobconnect.resumes.parse_profile import get_parser
from jobconnect.resumes.scan_reader import ScanReader, get_scan_reader

logger = logging.getLogger("jobconnect.api")

router = APIRouter()

# Errors the frontend can show directly; "code" is stable, "message" is human-readable
UPLOAD_ERROR_RESPONSES = {
    413: {"model": ErrorResponse, "description": "File is larger than the size limit"},
    415: {"model": ErrorResponse, "description": "File type not supported or content mismatch"},
    422: {"model": ErrorResponse,
          "description": "File is empty, unreadable, or a scan that could not be read"},
}

SCAN_HELP = ("Please upload the Word or Google Docs file instead, or a PDF saved from it "
             "(File, then Save as PDF or Download as PDF).")


def _fail(
    status: int, code: str, message: str, upload: "ResumeUpload", event: str = "resume_parse"
) -> NoReturn:
    """Log the failure without any file content or filename, then raise it."""
    log_event(event, "error", code, upload.file_type, upload.size, upload.started)
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def log_event(event: str, status: str, code: str, file_type: str, size: int, started: float,
              **counts: int) -> None:
    """One log line per request: outcome, file type, size, and timing. Never content."""
    duration_ms = (time.perf_counter() - started) * 1000
    extra = "".join(f" {k}={v}" for k, v in counts.items())
    logger.info(
        "%s status=%s code=%s type=%s size_bytes=%d duration_ms=%.1f%s",
        event, status, code, file_type or "unknown", size, duration_ms, extra,
    )


def _content_matches(file_type: str, data: bytes) -> bool:
    """Light check that the bytes look like the claimed file type."""
    if file_type == "pdf":
        return b"%PDF" in data[:1024]
    if file_type == "docx":
        return data.startswith(b"PK\x03\x04")  # DOCX is a ZIP archive
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return True  # Notepad's "Unicode" text files are UTF-16
    return b"\x00" not in data[:4096]  # plain text should not contain NUL bytes


@dataclass
class ResumeUpload:
    """A parsed upload plus what is needed to log the request (no content)."""

    started: float
    event: str = "resume_parse"
    file_type: str = ""
    size: int = 0
    profile: Optional[CandidateProfile] = None
    text_length: int = 0
    # Kept in memory for this request only (stored only for signed-in uploads)
    data: bytes = field(default=b"", repr=False)
    extraction: dict = field(default_factory=dict, repr=False)


def read_resume_upload(file: UploadFile, event: str = "resume_parse") -> ResumeUpload:
    """
    Validate an uploaded resume, extract its text, and parse it into a profile.

    The file is read into memory and discarded. Raises HTTPException with a stable error
    code for anything the frontend should show the user.
    """
    upload = read_resume_file(file, event)
    upload.profile = parse_extracted(upload)
    return upload


def read_resume_file(file: UploadFile, event: str = "resume_parse") -> ResumeUpload:
    """Validate an uploaded resume and extract its text, without parsing it."""
    upload = ResumeUpload(started=time.perf_counter(), event=event)
    file_type = PurePath(file.filename or "").suffix.lower().lstrip(".")
    allowed = [t.strip().lower() for t in settings.allowed_resume_types.split(",") if t.strip()]
    max_bytes = settings.max_resume_size_mb * 1024 * 1024
    # Only known types are logged: the rest of a filename can hold a name or phone number
    upload.file_type = file_type if file_type in allowed or file_type == "doc" else "other"

    if file_type == "doc":
        _fail(415, "unsupported_file_type",
              "Legacy .doc files are not supported. Please save the resume as .docx or PDF.",
              upload, event)
    if file_type not in allowed:
        _fail(415, "unsupported_file_type",
              f"Unsupported file type. Allowed types: {', '.join(allowed)}.", upload, event)

    # Read one byte past the limit so oversized files are detected without reading them fully
    data = file.file.read(max_bytes + 1)
    upload.size = len(data)

    if upload.size > max_bytes:
        _fail(413, "file_too_large",
              f"File is larger than {settings.max_resume_size_mb} MB.", upload, event)
    if upload.size == 0:
        _fail(422, "empty_file", "The uploaded file is empty.", upload, event)
    if not _content_matches(file_type, data):
        _fail(415, "content_mismatch",
              f"The file content does not look like a .{file_type} file.", upload, event)

    try:
        extraction = extract_text(io.BytesIO(data), file_type=file_type)
    except EmptyFileError:
        _fail(422, "empty_file", "No text could be found in the file.", upload, event)
    except UnsupportedFileTypeError as e:
        _fail(415, "unsupported_file_type", str(e), upload, event)
    except ExtractionError:
        _fail(422, "unreadable_file",
              "The file could not be read. It may be corrupted or password-protected.",
              upload, event)

    text = extraction["extracted_text"]
    # A scan is read later, after an account upload's reuse check, so a repeat costs nothing
    if extraction["needs_ocr"] and not text and scan_reader() is None:
        _fail(422, "ocr_required",
              "This PDF is a scanned picture of a resume, which JobConnect cannot read right "
              "now. " + SCAN_HELP, upload, event)

    upload.data, upload.extraction, upload.text_length = data, extraction, len(text)
    return upload


def scan_reader() -> Optional[ScanReader]:
    """The reader for scanned PDFs, when the AI resume reader is on and reachable."""
    parser = get_parser()
    if parser.parser_type != "bedrock_llm" or not parser.accepts_page_images:
        return None
    reader = get_scan_reader()
    return reader if reader.available else None


def read_scan(upload: ResumeUpload) -> None:
    """Replace a scanned PDF's missing text with the text read from its pictures.

    Raises HTTPException when the scan has no text of its own and cannot be read.
    """
    extraction = upload.extraction
    reader = scan_reader()
    scan = reader.read(upload.data) if reader else None
    if scan is None:
        if extraction["extracted_text"]:
            return  # the little text it has is parsed, with the scan warning
        _fail(422, "scan_unreadable",
              "This PDF is a scanned picture of a resume, and its text could not be read. "
              + SCAN_HELP, upload, upload.event)
    upload.extraction = {**extraction, "extracted_text": scan.text, "needs_ocr": False,
                         "multi_column": False, "warnings": scan.warnings}
    upload.text_length = len(scan.text)


def parse_extracted(upload: ResumeUpload) -> CandidateProfile:
    """Read the profile from an extracted upload with the configured parser.

    The LLM parser falls back to the rule-based one on errors. The only error raised is the
    422 for a scanned PDF that could not be read.
    """
    if upload.extraction.get("needs_ocr") and upload.file_type == "pdf":
        read_scan(upload)
    parser = get_parser()
    extraction = upload.extraction
    images = None
    if extraction.get("multi_column") and parser.accepts_page_images:
        try:
            images = page_images(upload.data)  # contact details are blacked out first
        except Exception as e:  # the text alone still gives a profile
            logger.warning("page_images status=error error=%s", type(e).__name__)
    profile = parser.parse(extraction["extracted_text"], page_images=images)

    # Surface extraction warnings (e.g. possible scanned pages) alongside parser warnings
    profile.warnings = extraction["warnings"] + profile.warnings
    return trim_to_limits(profile)


@router.post(
    "/resumes/parse",
    response_model=ResumeParseResponse,
    responses=UPLOAD_ERROR_RESPONSES,
    summary="Parse an uploaded resume",
    tags=["resumes"],
)
def parse_resume_upload(
    file: UploadFile = File(..., description="Resume as PDF, DOCX, or TXT"),
) -> ResumeParseResponse:
    """
    Extract text from an uploaded resume and return a structured candidate profile.

    The file is read into memory, parsed, and discarded. Nothing is stored.
    """
    upload = read_resume_upload(file)
    log_event("resume_parse", "ok", "parsed", upload.file_type, upload.size, upload.started)
    return ResumeParseResponse(
        profile=upload.profile,
        extracted_text_length=upload.text_length,
        processing_time_ms=round((time.perf_counter() - upload.started) * 1000, 1),
    )
