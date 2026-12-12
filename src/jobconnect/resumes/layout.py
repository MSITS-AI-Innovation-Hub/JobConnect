"""
Page layout checks for PDF resumes: is a page laid out in columns, and pictures of the pages.

Two-column resumes (a sidebar beside the jobs, or dates in their own column) can come out of
text extraction with the columns mixed together. For those, the AI reader is also shown a
picture of each page. One-column resumes go as text only, which is cheaper.

How a column layout is recognized: on a real two-column page there is a vertical gap that
almost no text line crosses, with text on both sides of it. A one-column page with dates
aligned to the right still has body lines running across the whole width, so it does not
count. Checked on 140 resumes (130 one-column, 10 two-column): all ten were found and no
one-column resume was flagged.
"""

from typing import List

import pymupdf

# A page counts as two columns when at most this share of its text crosses the gap...
MAX_CROSSING_SHARE = 0.10
# ...and each side of the gap holds at least this share (a narrow sidebar is enough)
MIN_SIDE_SHARE = 0.05
# Too few lines to judge (a cover page, a page with only a signature)
MIN_LINES = 8
# Where the gap may be, as a share of the page width
GAP_SEARCH = (0.2, 0.8)
# Pictures are made for at most this many pages, at this resolution
MAX_IMAGE_PAGES = 4
IMAGE_DPI = 100
# Longest side of a picture in pixels, so an oversized page cannot use gigabytes of memory
MAX_IMAGE_SIDE = 1600


def _lines(page) -> List[tuple]:
    """(left x, right x, character count) for each text line on the page."""
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if len(text) >= 2:
                out.append((line["bbox"][0], line["bbox"][2], len(text)))
    return out


def crossing_share(page) -> float:
    """
    The smallest share of the page's text that crosses a vertical gap with text on both
    sides. 0.0 means a clean gap (columns); 1.0 means no such gap exists.
    """
    lines = _lines(page)
    total = sum(n for _, _, n in lines)
    if len(lines) < MIN_LINES or not total:
        return 1.0
    width = page.rect.width
    best = 1.0
    for x in range(int(width * GAP_SEARCH[0]), int(width * GAP_SEARCH[1]), 4):
        left = sum(n for x0, x1, n in lines if x1 <= x + 3)
        right = sum(n for x0, x1, n in lines if x0 >= x - 3)
        if min(left, right) / total < MIN_SIDE_SHARE:
            continue
        crossing = sum(n for x0, x1, n in lines if x0 < x - 3 and x1 > x + 3)
        best = min(best, crossing / total)
    return best


def is_multi_column(doc) -> bool:
    """
    True when one of the first pages of an open PyMuPDF document is laid out in columns.
    Only the pages that would be pictured are checked, so a long PDF stays quick.
    """
    pages = min(len(doc), MAX_IMAGE_PAGES)
    return any(crossing_share(doc[i]) <= MAX_CROSSING_SHARE for i in range(pages))


def black_out_contact_details(page) -> None:
    """Remove email addresses and phone numbers from the page (the text itself, not just
    covered), leaving black boxes, the same details the text path replaces."""
    from jobconnect.resumes.bedrock_parser import _EMAIL_RE, _PHONE_RE

    text = page.get_text()
    for match in list(_EMAIL_RE.finditer(text)) + list(_PHONE_RE.finditer(text)):
        # A number split over two lines is searched for one line at a time. A piece with
        # fewer than 3 digits (a "+1" country code, or a stray "1" before the number) is
        # skipped, or every "1" on the page would be blacked out.
        for piece in (p.strip() for p in match.group(0).splitlines()):
            if piece and ("@" in piece or sum(c.isdigit() for c in piece) >= 3):
                for rect in page.search_for(piece):
                    page.add_redact_annot(rect, fill=(0, 0, 0))
    page.apply_redactions()


def page_images(pdf_bytes: bytes) -> List[bytes]:
    """PNG pictures of the first pages, with contact details blacked out first."""
    images = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in list(doc)[:MAX_IMAGE_PAGES]:
            black_out_contact_details(page)
            longest_inches = max(page.rect.width, page.rect.height, 1) / 72
            dpi = max(1, min(IMAGE_DPI, int(MAX_IMAGE_SIDE / longest_inches)))
            images.append(page.get_pixmap(dpi=dpi).tobytes("png"))
    return images
