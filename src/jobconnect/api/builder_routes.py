"""
POST /resumes/build: a formatted resume (PDF, Word, or a preview picture) from the resume
builder's answers.

The answers include a name and contact details. They are used to make the file and then
dropped: nothing is stored, sent to the AI reader, or logged (logs record format, page count,
and timing only).
"""

import base64
import logging
import time
from typing import Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from jobconnect.api.account_routes import content_disposition
from jobconnect.resumes.resume_builder import (
    ResumeDraft,
    render_docx,
    render_pdf,
    render_preview,
)

logger = logging.getLogger("jobconnect.api")
router = APIRouter(tags=["resume builder"])

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class ResumePreview(BaseModel):
    image: str  # data URL of a PNG of page 1
    pages: int


def _filename(draft: ResumeDraft, extension: str) -> str:
    name = " ".join(draft.name.split())[:80]
    return f"Resume - {name}.{extension}" if name else f"Resume.{extension}"


@router.post("/resumes/build", summary="Make a formatted resume from the builder's answers",
             responses={200: {"content": {"application/pdf": {}, DOCX_TYPE: {},
                                          "application/json": {}}}})
def build_resume(draft: ResumeDraft,
                 format: Literal["pdf", "docx", "preview"] = Query("pdf")):
    """
    `format=pdf` or `docx` returns the file to download; `preview` returns
    `{"image": "data:image/png;base64,...", "pages": 1}` for showing page 1.
    The answers are not stored.
    """
    started = time.perf_counter()
    if format == "preview":
        png, pages = render_preview(draft)
        body = ResumePreview(image="data:image/png;base64," + base64.b64encode(png).decode(),
                             pages=pages)
        result = body
    elif format == "docx":
        result = Response(render_docx(draft), media_type=DOCX_TYPE, headers={
            "Content-Disposition": content_disposition(_filename(draft, "docx"), "docx"),
            "Cache-Control": "no-store"})
        pages = 0
    else:
        result = Response(render_pdf(draft), media_type="application/pdf", headers={
            "Content-Disposition": content_disposition(_filename(draft, "pdf"), "pdf"),
            "Cache-Control": "no-store"})
        pages = 0
    logger.info("resume_build status=ok format=%s pages=%d duration_ms=%.1f", format, pages,
                (time.perf_counter() - started) * 1000)
    return result
