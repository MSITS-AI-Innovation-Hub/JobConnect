#!/usr/bin/env python3
"""
Compare the rule-based and AI (Bedrock) resume readers against hand-written answer keys.

Uses the public LiveCareer resume dataset (Resume.csv from
huggingface.co/datasets/Divyaamith/Kaggle-Resume), saved under data/benchmark/, which Git
ignores. Nothing from the dataset is committed.

Steps:
    python scripts/benchmark_parsers.py prepare   # pick 50 resumes, make PDFs, extract text
    (write data/benchmark/keys/<id>.json for each resume: see KEY_FORMAT)
    python scripts/benchmark_parsers.py run       # run both readers (AI reader: about $0.50)
    python scripts/benchmark_parsers.py score     # print the comparison
    python scripts/benchmark_parsers.py --set holdout prepare --count 30   # a second set

KEY_FORMAT (one JSON file per resume, written by reading the resume text):
    {"skills": ["..."], "certifications": ["..."],
     "highest_degree_level": 0-4 or null   (0 high school, 1 associate, 2 bachelor,
                                             3 master, 4 doctorate),
     "degree_field": "..." or null,
     "jobs": [{"title": "...", "start": "MM/YYYY" or "YYYY" or null,
               "end": "MM/YYYY" or "YYYY" or "Present" or null}]}
"""

import argparse
import csv
import json
import random
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

BENCHMARK = Path(__file__).parent.parent / "data" / "benchmark"
CSV_PATH = BENCHMARK / "download" / "Resume.csv"
# A resume set: manifest.json, resumes/, keys/, outputs/. "--set holdout" uses a second set
# of different resumes, for checking changes that were tuned on the first one.
ROOT = BENCHMARK
RESUMES = ROOT / "resumes"
KEYS = ROOT / "keys"
OUTPUTS = ROOT / "outputs"


def use_set(name: str) -> None:
    global ROOT, RESUMES, KEYS, OUTPUTS
    ROOT = BENCHMARK if name == "main" else BENCHMARK / name
    RESUMES, KEYS, OUTPUTS = ROOT / "resumes", ROOT / "keys", ROOT / "outputs"


def _used_ids() -> set:
    """Resume ids already in any set, so a new set never repeats them."""
    ids = set()
    for manifest in BENCHMARK.glob("**/manifest.json"):
        ids |= {item["id"] for item in json.loads(manifest.read_text())}
    return ids
PARSERS = ("rule_based", "bedrock_llm")
# AI reader calls sent at once; well under Bedrock's default request limits
PARALLEL_CALLS = 8
# "Present" in the answer keys and in both readers is measured to the same day
TODAY = date(2026, 11, 15)


# ---------------------------------------------------------------- prepare

MAX_PAGES = 15
_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)


def _html_to_pdf(html: str, path: Path) -> bool:
    """
    Lay the resume's HTML out as a letter-size PDF. Images are dropped (they only bloat the
    file). Returns False for a page that cannot be laid out, which otherwise loops forever
    (an element larger than the page), so that resume is skipped.
    """
    import pymupdf

    story = pymupdf.Story(html=_IMG_RE.sub("", html))
    writer = pymupdf.DocumentWriter(str(path))
    page = pymupdf.paper_rect("letter")
    more, pages = 1, 0
    while more and pages < MAX_PAGES:
        device = writer.begin_page(page)
        more, _ = story.place(page + (54, 54, -54, -54))
        story.draw(device)
        writer.end_page()
        pages += 1
    writer.close()
    if more:
        path.unlink(missing_ok=True)
    return not more


def prepare(count: int, seed: int) -> None:
    from jobconnect.resumes.extract_text import extract_text

    csv.field_size_limit(sys.maxsize)
    used = _used_ids()
    rows = [r for r in csv.DictReader(CSV_PATH.open(encoding="utf-8")) if r["ID"] not in used]
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["Category"]].append(row)
    rng = random.Random(seed)
    for category in sorted(by_category):
        rng.shuffle(by_category[category])
    per_category = max(1, count // len(by_category))

    RESUMES.mkdir(parents=True, exist_ok=True)
    manifest, skipped = [], 0

    def take(row) -> bool:
        nonlocal skipped
        pdf = RESUMES / f"{row['ID']}.pdf"
        if not _html_to_pdf(row["Resume_html"], pdf):
            skipped += 1
            return False
        text = extract_text(pdf)["extracted_text"]
        (RESUMES / f"{row['ID']}.txt").write_text(text, encoding="utf-8")
        manifest.append({"id": row["ID"], "category": row["Category"]})
        return True

    # About the same number from each category, then random ones to reach the count
    leftovers = []
    for category in sorted(by_category):
        candidates, taken = by_category[category], 0
        while candidates and taken < per_category:
            taken += take(candidates.pop())
        leftovers += candidates
    rng.shuffle(leftovers)
    while leftovers and len(manifest) < count:
        take(leftovers.pop())

    (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(manifest)} resumes in {RESUMES} ({skipped} skipped: could not be laid out)")


# ---------------------------------------------------------------- run

def run(only: Optional[str]) -> None:
    from jobconnect.resumes.bedrock_parser import BedrockLLMParser
    from jobconnect.resumes.rule_based_parser import RuleBasedParser

    readers = {"rule_based": RuleBasedParser(), "bedrock_llm": BedrockLLMParser(today=TODAY)}
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for name, reader in readers.items():
        if only and name != only:
            continue
        out_dir = OUTPUTS / name
        out_dir.mkdir(parents=True, exist_ok=True)

        def parse_one(item, reader=reader, out_dir=out_dir):
            text = (RESUMES / f"{item['id']}.txt").read_text(encoding="utf-8")
            started = time.perf_counter()
            result = reader.parse(text).model_dump()
            result["seconds"] = round(time.perf_counter() - started, 2)
            (out_dir / f"{item['id']}.json").write_text(json.dumps(result, indent=1))

        # Bedrock calls wait on the network, so several run at once (boto3 clients are
        # thread-safe); the rule-based reader is instant and runs in order.
        workers = PARALLEL_CALLS if name == "bedrock_llm" else 1
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(parse_one, manifest))
        print(f"{name}: {len(manifest)} resumes done")


# ---------------------------------------------------------------- score

_WORD = re.compile(r"[a-z0-9+#]+")
_STOP = {"a", "an", "and", "the", "of", "in", "for", "with", "on", "to", "at", "&"}


def _words(text: str) -> set:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def _same(a: str, b: str) -> bool:
    """Loose match: one name's words contain the other's, or they mostly overlap."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    if wa <= wb or wb <= wa:
        return True
    return len(wa & wb) / len(wa | wb) >= 0.6


def _month_year(value: Optional[str]):
    if not value:
        return None
    if value.strip().lower() in ("present", "current", "now"):
        return TODAY.year, TODAY.month
    m = re.match(r"^(\d{1,2})/(\d{4})$", value.strip())
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.match(r"^(\d{4})$", value.strip())
    return (int(m.group(1)), None) if m else None


def key_years(job: Dict) -> Optional[float]:
    start, end = _month_year(job.get("start")), _month_year(job.get("end"))
    if not start or not end:
        return None
    if start[1] and end[1]:
        return round(((end[0] - start[0]) * 12 + end[1] - start[1]) / 12, 1)
    return float(end[0] - start[0])


def _degree_level(profile: Dict) -> Optional[int]:
    from jobconnect.api.schemas import CandidateProfile
    from jobconnect.matching.requirements import resume_degree_level

    return resume_degree_level(CandidateProfile(**{
        k: v for k, v in profile.items() if k in CandidateProfile.model_fields}))


def _match_jobs(key_jobs: List[Dict], got_jobs: List[Dict]):
    """Greedy one-to-one matching of job titles, in order."""
    used, pairs = set(), []
    for kj in key_jobs:
        for i, gj in enumerate(got_jobs):
            if i not in used and gj.get("title") and _same(kj["title"], gj["title"]):
                used.add(i)
                pairs.append((kj, gj))
                break
    return pairs


class Tally:
    def __init__(self):
        self.hit = defaultdict(float)
        self.total = defaultdict(float)

    def add(self, metric: str, hit: float, total: float = 1) -> None:
        self.hit[metric] += hit
        self.total[metric] += total

    def pct(self, metric: str) -> str:
        t = self.total[metric]
        return f"{100 * self.hit[metric] / t:5.1f}%" if t else "   n/a"


LABELS = {"rule_based": "rule-based", "bedrock_llm": "AI reader"}


def score(readers=PARSERS) -> None:
    """Compare output folders (default: the two readers) against the answer keys."""
    manifest = json.loads((ROOT / "manifest.json").read_text())
    tallies = {name: Tally() for name in readers}
    extra = {name: defaultdict(float) for name in readers}
    scored = 0
    for item in manifest:
        key_path = KEYS / f"{item['id']}.json"
        if not key_path.exists():
            continue
        key = json.loads(key_path.read_text())
        scored += 1
        key_jobs = [j for j in key.get("jobs", []) if j.get("title")]
        for name in readers:
            got = json.loads((OUTPUTS / name / f"{item['id']}.json").read_text())
            t, x = tallies[name], extra[name]
            x["seconds"] += got["seconds"]
            x["skills"] += len(got["skills"])
            if any("AI resume reader was unavailable" in w for w in got["warnings"]):
                x["fallbacks"] += 1

            # Jobs: found (recall), extra or wrong entries (precision), durations
            pairs = _match_jobs(key_jobs, got["experience"])
            t.add("job titles found", len(pairs), len(key_jobs))
            t.add("job entries correct", len(pairs), len(got["experience"]))
            for kj, gj in pairs:
                want = key_years(kj)
                if want is not None:
                    have = gj.get("years")
                    t.add("job durations", have is not None and abs(have - want) <= 0.2)

            # Total experience, used by "N years required" checks
            want_total = [key_years(j) for j in key_jobs]
            want_total = [y for y in want_total if y is not None]
            if want_total:
                have_total = [j["years"] for j in got["experience"] if j.get("years") is not None]
                t.add("total years within 1", bool(have_total)
                      and abs(sum(have_total) - sum(want_total)) <= 1.0)

            # Education, used by degree requirement checks
            t.add("highest degree level", _degree_level(got) == key.get("highest_degree_level"))
            if key.get("degree_field"):
                t.add("degree field", any(
                    e.get("field") and _same(key["degree_field"], e["field"])
                    for e in got["education"]))

            # Skills and certifications the resume names
            key_skills = key.get("skills", [])
            t.add("skills found", sum(
                any(_same(s, g) for g in got["skills"]) for s in key_skills), len(key_skills))
            certs = key.get("certifications", [])
            t.add("certifications found", sum(
                any(_same(c, g) for g in got["certifications"]) for c in certs), len(certs))

    if not scored:
        print("No answer keys found in", KEYS)
        return
    metrics = list(tallies[readers[0]].total)
    print(f"Scored {scored} resumes\n")
    print(f"{'':24} " + " ".join(f"{LABELS.get(n, n)[:12]:>12}" for n in readers))
    for metric in metrics:
        print(f"{metric:24} " + " ".join(f"{tallies[n].pct(metric):>12}" for n in readers))
    print()
    for label, field, fmt in (("avg skills listed", "skills", "{:12.1f}"),
                              ("avg seconds", "seconds", "{:12.2f}"),
                              ("AI fallbacks", "fallbacks", "{:12.0f}")):
        values = [extra[n][field] / (1 if field == "fallbacks" else scored) for n in readers]
        print(f"{label:24} " + " ".join(fmt.format(v) for v in values))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--set", default="main", help='resume set: "main" or e.g. "holdout"')
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--count", type=int, default=50)
    p.add_argument("--seed", type=int, default=7)
    r = sub.add_parser("run")
    r.add_argument("--only", choices=PARSERS)
    sc = sub.add_parser("score")
    sc.add_argument("--readers", nargs="+", default=list(PARSERS),
                    help="output folders to compare (default: rule_based bedrock_llm)")
    args = parser.parse_args()
    use_set(args.set)
    if not CSV_PATH.exists() and args.command == "prepare":
        print(f"Download Resume.csv into {CSV_PATH.parent} first (see the docstring).")
        return 1
    if args.command == "prepare":
        prepare(args.count, args.seed)
    elif args.command == "run":
        run(args.only)
    else:
        score(args.readers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
