#!/usr/bin/env python3
"""
Does showing the AI reader the resume's page images help with two-column layouts?

Builds two-column PDFs from benchmark resumes that already have answer keys (set 3), then
runs the AI reader two ways and scores both with scripts/benchmark_parsers.py:
- text_only: today's path (PyMuPDF text, then Claude)
- page_images: the same text plus a picture of each page, with email addresses and phone
  numbers blacked out on the page before the picture is taken

Layouts, drawn row by row across the columns the way many templates and Word tables
export, which is what scrambles extracted text:
- sidebar: skills, education, and similar sections in a narrow left column; summary and
  jobs in a wide right column
- datecol: the same, plus each job's dates in their own column beside the job

Usage (data stays in data/benchmark/layout/, which Git ignores):
    python scripts/layout_experiment.py make
    python scripts/layout_experiment.py run       # about $0.50
    python scripts/benchmark_parsers.py --set layout score \
        --readers rule_based text_only page_images
"""

import argparse
import json
import logging
import re
import shutil
import sys
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

BENCHMARK = Path(__file__).parent.parent / "data" / "benchmark"
SOURCE = BENCHMARK / "set3"
ROOT = BENCHMARK / "layout"
SIDEBAR_WORDS = ("skill", "highlight", "education", "certification", "language", "interest",
                 "affiliation", "accomplishment", "qualification", "personal information")
# Letter page, points
PAGE_W, PAGE_H, MARGIN = 612, 792, 36
FONT_SIZE, LINE_H = 8.5, 11
PARALLEL_CALLS = 8
PAGE_DPI = 100


# ---------------------------------------------------------------- make

def _sections(text: str):
    """Split resume text into (heading, lines) using short title-case heading lines."""
    sections, current = [], ("", [])
    for line in text.splitlines():
        stripped = line.strip()
        if (re.fullmatch(r"[A-Z][A-Za-z &]{3,35}", stripped) and len(stripped.split()) <= 4
                and stripped.lower() not in ("company name",)):
            sections.append(current)
            current = (stripped, [])
        elif stripped:
            current[1].append(stripped)
    sections.append(current)
    return [s for s in sections if s[0] or s[1]]


def _wrap(lines: List[str], width: int) -> List[str]:
    out = []
    for line in lines:
        out += textwrap.wrap(line, width) or [""]
    return out


def _build_pdf(text: str, path: Path, date_column: bool) -> None:
    import pymupdf

    from jobconnect.resumes.parse_profile import DATE_RANGE_RE

    left, right, dates = [], [], []
    for heading, lines in _sections(text):
        if any(w in heading.lower() for w in SIDEBAR_WORDS):
            left += [heading.upper()] + _wrap(lines, 36) + [""]
            continue
        if heading:
            right.append(heading.upper())
            dates.append("")
        for line in lines:
            date_text = ""
            match = DATE_RANGE_RE.search(line) if date_column else None
            if match:
                date_text = match.group(0)
                line = (line[: match.start()] + line[match.end():]).strip()
            wrapped = textwrap.wrap(line, 62 if date_column else 76) or [""]
            right += wrapped
            dates += [date_text] + [""] * (len(wrapped) - 1)
        right.append("")
        dates.append("")

    left_x, date_x = MARGIN, 214
    right_x = 290 if date_column else 214
    doc = pymupdf.open()
    page, y = None, PAGE_H
    for row in range(max(len(left), len(right))):
        if y > PAGE_H - MARGIN:
            page, y = doc.new_page(width=PAGE_W, height=PAGE_H), MARGIN + FONT_SIZE
        # One row at a time across all columns, so the PDF stores the columns interleaved
        if row < len(left) and left[row]:
            page.insert_text((left_x, y), left[row], fontsize=FONT_SIZE)
        if date_column and row < len(dates) and dates[row]:
            page.insert_text((date_x, y), dates[row], fontsize=FONT_SIZE)
        if row < len(right) and right[row]:
            page.insert_text((right_x, y), right[row], fontsize=FONT_SIZE)
        y += LINE_H
    doc.save(str(path))
    doc.close()


def make(count: int) -> None:
    from jobconnect.resumes.extract_text import extract_text

    manifest = json.loads((SOURCE / "manifest.json").read_text())
    # Resumes with at least two dated jobs in the answer key, so layout can mislead dates
    usable = []
    for item in manifest:
        key = json.loads((SOURCE / "keys" / f"{item['id']}.json").read_text())
        if sum(1 for j in key["jobs"] if j.get("start") and j.get("end")) >= 2:
            usable.append(item)
    chosen = usable[:count]

    for sub in ("resumes", "keys"):
        (ROOT / sub).mkdir(parents=True, exist_ok=True)
    out = []
    for n, item in enumerate(chosen):
        layout = "datecol" if n % 2 else "sidebar"
        text = (SOURCE / "resumes" / f"{item['id']}.txt").read_text(encoding="utf-8")
        pdf = ROOT / "resumes" / f"{item['id']}.pdf"
        _build_pdf(text, pdf, date_column=(layout == "datecol"))
        extracted = extract_text(pdf)["extracted_text"]
        (ROOT / "resumes" / f"{item['id']}.txt").write_text(extracted, encoding="utf-8")
        shutil.copy(SOURCE / "keys" / f"{item['id']}.json", ROOT / "keys" / f"{item['id']}.json")
        out.append({"id": item["id"], "category": item["category"], "layout": layout})
    (ROOT / "manifest.json").write_text(json.dumps(out, indent=1))
    print(f"{len(out)} layout PDFs in {ROOT / 'resumes'}")


# ---------------------------------------------------------------- run

def page_images(pdf_path: Path) -> List[bytes]:
    """PNG of each page, with email addresses and phone numbers blacked out first."""
    import pymupdf

    from jobconnect.resumes.bedrock_parser import _EMAIL_RE, _PHONE_RE

    doc = pymupdf.open(str(pdf_path))
    images = []
    for page in doc:
        text = page.get_text()
        for match in list(_EMAIL_RE.finditer(text)) + list(_PHONE_RE.finditer(text)):
            for rect in page.search_for(match.group(0)):
                page.add_redact_annot(rect, fill=(0, 0, 0))
        page.apply_redactions()
        images.append(page.get_pixmap(dpi=PAGE_DPI).tobytes("png"))
    doc.close()
    return images


def _image_parser_class():
    from jobconnect.resumes import bedrock_parser as bp

    class PageImageParser(bp.BedrockLLMParser):
        """The AI reader with page pictures added to the request (experiment only)."""

        def __init__(self, images: List[bytes], **kwargs):
            super().__init__(**kwargs)
            self.images = images

        def _call_model(self, text):
            content = [{"text": "Pictures of the resume pages, for layout. Use them to tell "
                                "which dates, titles, and sections belong together:"}]
            content += [{"image": {"format": "png", "source": {"bytes": img}}}
                        for img in self.images]
            content.append({"text": f"The resume's extracted text:\n<resume>\n{text}\n</resume>"})
            response = self._get_client().converse(
                modelId=self.model_id,
                system=[{"text": bp.SYSTEM_PROMPT}],
                messages=[{"role": "user", "content": content}],
                inferenceConfig={"maxTokens": bp.MAX_OUTPUT_TOKENS, "temperature": 0},
                toolConfig={
                    "tools": [{"toolSpec": {
                        "name": bp.TOOL_NAME,
                        "description": "Record the facts stated in the resume.",
                        "inputSchema": {"json": bp.TOOL_SCHEMA},
                    }}],
                    "toolChoice": {"tool": {"name": bp.TOOL_NAME}},
                },
            )
            if response.get("stopReason") != "tool_use":
                raise bp.LLMOutputError(f"stop_reason={response.get('stopReason')}")
            for block in response["output"]["message"]["content"]:
                tool_use = block.get("toolUse")
                if tool_use and tool_use.get("name") == bp.TOOL_NAME:
                    return (bp._ModelOutput.model_validate(tool_use["input"]),
                            response.get("usage", {}))
            raise bp.LLMOutputError("no tool call")

    return PageImageParser


class _TokenLog(logging.Handler):
    """Collects token counts from the parser's own log lines (no resume content)."""

    def __init__(self):
        super().__init__()
        # Not "self.lock": logging.Handler already holds that one while calling emit()
        self.rows_lock, self.rows = threading.Lock(), []

    def emit(self, record):
        m = re.search(r"input_tokens=(\d+) output_tokens=(\d+)", record.getMessage())
        if m:
            with self.rows_lock:
                self.rows.append((int(m.group(1)), int(m.group(2))))


def run() -> None:
    from benchmark_parsers import TODAY

    from jobconnect.resumes.bedrock_parser import BedrockLLMParser
    from jobconnect.resumes.rule_based_parser import RuleBasedParser

    manifest = json.loads((ROOT / "manifest.json").read_text())
    image_parser = _image_parser_class()
    shared = BedrockLLMParser(today=TODAY)
    log = logging.getLogger("jobconnect.resumes")
    log.setLevel(logging.INFO)

    def reader_for(variant, item):
        if variant == "rule_based":
            return RuleBasedParser()
        if variant == "text_only":
            return shared
        return image_parser(page_images(ROOT / "resumes" / f"{item['id']}.pdf"),
                            today=TODAY, client=shared._get_client())

    for variant in ("rule_based", "text_only", "page_images"):
        out_dir = ROOT / "outputs" / variant
        out_dir.mkdir(parents=True, exist_ok=True)
        tokens = _TokenLog()
        log.addHandler(tokens)

        def one(item, variant=variant, out_dir=out_dir):
            text = (ROOT / "resumes" / f"{item['id']}.txt").read_text(encoding="utf-8")
            reader = reader_for(variant, item)
            started = time.perf_counter()
            result = reader.parse(text).model_dump()
            result["seconds"] = round(time.perf_counter() - started, 2)
            (out_dir / f"{item['id']}.json").write_text(json.dumps(result, indent=1))

        with ThreadPoolExecutor(PARALLEL_CALLS if variant != "rule_based" else 1) as pool:
            list(pool.map(one, manifest))
        log.removeHandler(tokens)
        if tokens.rows:
            n = len(tokens.rows)
            inp = sum(r[0] for r in tokens.rows) / n
            out = sum(r[1] for r in tokens.rows) / n
            cost = inp * 3.3e-6 + out * 16.5e-6  # Sonnet 4.5, US inference profile
            print(f"{variant}: {n} resumes, avg {inp:.0f} input / {out:.0f} output tokens, "
                  f"about ${cost:.4f} per resume")
        else:
            print(f"{variant}: {len(manifest)} resumes done")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = parser.add_subparsers(dest="command", required=True)
    m = sub.add_parser("make")
    m.add_argument("--count", type=int, default=10)
    sub.add_parser("run")
    args = parser.parse_args()
    if args.command == "make":
        make(args.count)
    else:
        sys.path.insert(0, str(Path(__file__).parent))
        run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
