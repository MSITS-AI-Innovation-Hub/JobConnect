"""
MDES job postings from the public WINGS job search (wings.mdes.ms.gov).

Permission: on 2026-11-17 the project lead reported that MDES approved pulling postings
from this site for JobConnect, which is being built for MDES. The site's robots.txt asks
crawlers to stay away, so this collector exists only under that approval, and it is
deliberately gentle: one connection, a fixed pause between requests, a request budget per
run, a JobConnect User-Agent, and it stops at the first error or maintenance page.

How it works:
- The search has no "all jobs" option and no feed. A title search for one letter matches
  titles with a word starting with that letter, newest first, 10 per page. Searching a few
  letters covers almost every posting; duplicates are skipped by job ID.
- Each job has a stable page, https://wings.mdes.ms.gov/wings/job/<ID>, which holds the
  description and details. It is also the apply link we show, so people apply through MDES.
- Collecting and loading are separate. ``collect`` appends raw records to a JSON Lines file
  and never fetches a job it already has, so an interrupted run resumes where it stopped.
  ``MdesWingsSource`` reads that file for the normal ingestion.
- Only the newest postings are kept (a window of days and a cap); older jobs expire through
  ``expires_at`` instead of full-site sweeps.
"""

import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional

from lxml import html as lxml_html

from jobconnect.jobs.sources.base import JobPage, JobSource, SourceFetchError

logger = logging.getLogger("jobconnect.jobs")

BASE_URL = "https://wings.mdes.ms.gov"
LOOKUP_PATH = "/wings/spring/self-service/job-order/job-order-lookup"
JOB_URL = BASE_URL + "/wings/job/{job_id}"
USER_AGENT = ("JobConnect/1.0 (Mississippi State University AI Innovation Hub; "
              "job matching built for MDES)")
STATEWIDE = "350"  # the search's "Statewide" distance option
# Title words starting with these letters: the vowels first, then the consonants that start
# common titles without a vowel-initial word (Truck Driver, Cook, CNA, RN, LPN, Teacher...)
SEARCH_LETTERS = ("a", "e", "o", "i", "u", "c", "d", "t", "s", "r", "m", "n", "p", "l")
DEFAULT_DELAY_SECONDS = 3.0
BUSY_STATUSES = {429, 502, 503, 504}  # the server is busy: wait once, then try again
BUSY_WAIT_SECONDS = 60
DEFAULT_BUDGET = 6000  # requests per run
DEFAULT_WINDOW_DAYS = 30
DEFAULT_MAX_JOBS = 3000  # new jobs per run
EXPIRE_AFTER_DAYS = 45  # a collected job is hidden this long after it was posted

_MAINTENANCE_RE = re.compile(r"\b(down for maintenance|under maintenance|undergoing maintenance"
                             r"|maintenance mode|temporarily unavailable)\b", re.I)
_POSTED_RE = re.compile(r"Posted on (\d{1,2})/(\d{1,2})/(\d{4})")
_OPENINGS_RE = re.compile(r"(\d+)\s+Openings?")
_TOTAL_RE = re.compile(r"([\d,]+)\s+Jobs?\s+Matching")
_MONEY_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")


class CollectorStoppedError(RuntimeError):
    """The collector stopped on purpose (an error, a maintenance page, or the budget)."""


# -- reading the pages ------------------------------------------------------------------


@dataclass
class ListedJob:
    """One item of a search results page."""

    job_id: str
    title: str
    company: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    posted: Optional[str] = None  # ISO date
    openings: Optional[int] = None
    hours: Optional[str] = None  # "Full-Time" / "Part-Time"
    remote: bool = False


@dataclass
class JobDetail:
    """The fields read from a job's own page."""

    title: Optional[str] = None
    company: Optional[str] = None
    source: Optional[str] = None  # MDES, NLX, SPB...
    job_type: Optional[str] = None  # e.g. "Full-Time - Permanent"
    occupation: Optional[str] = None  # O*NET occupation title, e.g. "Registered Nurses"
    openings: Optional[int] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    address: List[str] = field(default_factory=list)
    hours_per_week: Optional[str] = None
    pay_min: Optional[float] = None
    pay_max: Optional[float] = None
    pay_unit: Optional[str] = None  # "Hour", "Year"...
    drivers_license: Optional[str] = None
    minimum_age: Optional[str] = None
    description: Optional[str] = None


def _text(node) -> str:
    return " ".join(node.text_content().split()) if node is not None else ""


def _block_text(node) -> str:
    """Text with line breaks at block elements, for descriptions."""
    if node is None:
        return ""
    # Line breaks in the page source are formatting, not text: fold them first
    for element in node.iter():
        if isinstance(element.tag, str):
            if element.text:
                element.text = re.sub(r"\s+", " ", element.text)
            if element.tail:
                element.tail = re.sub(r"\s+", " ", element.tail)
    for br in node.iter("br"):
        br.tail = "\n" + (br.tail or "")
    for block in node.iter("div", "p", "li", "tr", "h1", "h2", "h3", "h4", "ul", "ol"):
        block.tail = "\n" + (block.tail or "")
        if block.tag == "li":
            block.text = "- " + (block.text or "")
    lines = [" ".join(line.split()) for line in node.text_content().split("\n")]
    return "\n".join(line for line in lines if line)


def parse_results(page: str) -> tuple:
    """(listed jobs, total matching or None) from a search results page."""
    tree = lxml_html.fromstring(page)
    total_match = _TOTAL_RE.search(" ".join(tree.text_content().split()))
    total = int(total_match.group(1).replace(",", "")) if total_match else None
    jobs: List[ListedJob] = []
    for link in tree.xpath('//*[@id="job-matches-results"]//a[contains(@href, "_eventId=view")]'):
        href = link.get("href") or ""
        id_match = re.search(r"selectedId=([A-Za-z0-9_-]+)", href)
        if "_eventId=view" not in href or not id_match:
            continue
        title_node = link.xpath('.//*[contains(@class, "result-title")]')
        title = _text(title_node[0]) if title_node else ""
        rows = link.xpath('.//div[contains(@class, "row")]')
        company, city, state = None, None, None
        for row in rows:
            where = row.xpath('.//span[contains(@class, "hidden-xs")]')
            if where and _text(where[0]).startswith("in "):
                place = _text(where[0])[3:]
                parts = [p.strip() for p in place.split(",") if p.strip()]
                city = parts[0] if parts else None
                state = parts[1] if len(parts) > 1 else None
                cell = row.xpath('./div[contains(@class, "col-md-10")]')
                full = _text(cell[0]) if cell else ""
                company = full[: full.rfind(" in ")].strip() if " in " in full else None
                break
        posted_node = link.xpath('.//*[contains(@class, "result-posted")]')
        posted_text = _text(posted_node[0]) if posted_node else ""
        posted = None
        date_match = _POSTED_RE.search(posted_text)
        if date_match:
            month, day, year = (int(x) for x in date_match.groups())
            posted = date(year, month, day).isoformat()
        openings_match = _OPENINGS_RE.search(posted_text)
        hours_node = link.xpath('.//*[contains(@class, "scheduled-hours")]')
        hours = _text(hours_node[0]) or None if hours_node else None
        jobs.append(ListedJob(
            job_id=id_match.group(1), title=title, company=company or None, city=city,
            state=state, posted=posted,
            openings=int(openings_match.group(1)) if openings_match else None,
            # The hours label reads "Remote" (instead of Full-Time) for remote jobs
            hours=hours, remote=(hours or "").strip().lower() == "remote",
        ))
    return jobs, total


def _labeled_values(tree) -> Dict[str, object]:
    """Map each detail label ("Company", "Pay Range"...) to the element after it."""
    values: Dict[str, object] = {}
    for label in tree.xpath('//div[contains(@class, "detail-label")]'):
        # The label is the <small> text; some labels also hold a help tooltip
        small = label.xpath("./small")
        name = _text(small[0]) if small else _text(label)
        sibling = label.getnext()
        if name and sibling is not None and name not in values:
            values[name] = sibling
    return values


def _money(text: str) -> Optional[float]:
    match = _MONEY_RE.search(text or "")
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    return value or None  # "$0.00" means not given


def parse_detail(page: str) -> JobDetail:
    tree = lxml_html.fromstring(page)
    values = _labeled_values(tree)
    heading = tree.xpath('//*[@id="job-title-header"]')
    # The heading's own text, without the "#ID" label inside it
    title = " ".join(" ".join(heading[0].xpath("./text()")).split()) if heading else ""

    def value(name: str) -> Optional[str]:
        node = values.get(name)
        text = _text(node) if node is not None else ""
        return text or None

    detail = JobDetail(
        title=title or None,
        company=value("Company"),
        source=value("Source"),
        occupation=value("Occupation"),
        hours_per_week=value("Work Hours Per Week"),
        drivers_license=value("Driver's License"),
        minimum_age=value("Minimum Age"),
    )
    job_type = value("Job Type")
    if job_type:
        # "Full-Time - Permanent Jobs on this site are..." -> "Full-Time - Permanent"
        detail.job_type = re.split(r"\s+(?:Jobs on this site|The duration)", job_type)[0]
    openings = value("Openings Available")
    if openings and openings.split()[0].isdigit():
        detail.openings = int(openings.split()[0])
    if detail.minimum_age and not re.match(r"^\d+$", detail.minimum_age.split()[-1]):
        detail.minimum_age = None  # only the explanation, no age given
    elif detail.minimum_age:
        detail.minimum_age = detail.minimum_age.split()[-1]

    pay = values.get("Pay Range")
    if pay is not None:
        pay_text = _text(pay)
        min_part = pay_text.split("Max:")[0]
        detail.pay_min = _money(min_part)
        if "Max:" in pay_text:
            detail.pay_max = _money(pay_text.split("Max:")[1])
        unit = re.search(r"per\s+(\w+)", pay_text)
        detail.pay_unit = unit.group(1) if unit else None

    for name, attr in (("map-location-latitude", "latitude"),
                       ("map-location-longitude", "longitude")):
        node = tree.xpath(f'//div[contains(@class, "{name}")]')
        if node:
            try:
                setattr(detail, attr, float(_text(node[0])))
            except ValueError:
                pass
    address = tree.xpath('//*[@id="job-address"]')
    if address:
        detail.address = [line for line in _block_text(address[0]).split("\n") if line]

    for toggle in tree.xpath('//a[contains(@class, "more-less-toggler")]'):
        toggle.drop_tree()
    full = tree.xpath('//*[starts-with(@id, "full-job-descr")]')
    short = tree.xpath('//*[starts-with(@id, "short-job-descr")]')
    description = _block_text(full[0]) if full else (_block_text(short[0]) if short else "")
    description = re.sub(r"\n?(?:\.\.\. )?(?:See (?:All|Less)|Show (?:Less|More)(?: Text)?)\s*$",
                         "", description)
    detail.description = description.strip() or None
    return detail


# -- fetching, politely -------------------------------------------------------------------


class PoliteClient:
    """
    Requests to WINGS one at a time, with a pause before each and a per-run budget.
    Any non-200 answer, network error, or maintenance page stops the run.

    Job pages are fetched in a separate session: the site keeps only a few recent steps
    per session, so opening job pages in the search's session ends the search after about
    five of them (the next results page comes back empty).
    """

    def __init__(self, delay: float = DEFAULT_DELAY_SECONDS, budget: int = DEFAULT_BUDGET,
                 session=None, sleep: Callable[[float], None] = time.sleep,
                 detail_session=None):
        import requests

        self.session = session or requests.Session()
        # A given search session (tests) is reused for job pages unless one is given too
        self.detail_session = detail_session or (requests.Session() if session is None
                                                 else self.session)
        for each in (self.session, self.detail_session):
            each.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.budget = budget
        self.used = 0
        self._sleep = sleep
        self._last = 0.0

    def _wait(self) -> None:
        if self.used >= self.budget:
            raise CollectorStoppedError(f"request budget of {self.budget} used up")
        pause = self.delay - (time.monotonic() - self._last)
        if self._last and pause > 0:
            self._sleep(pause)
        self.used += 1

    def request(self, method: str, url: str, data: Optional[dict] = None,
                detail: bool = False) -> str:
        """
        One request; ``detail=True`` uses the job-page session, never the search's. A busy
        answer (503 and the like) is retried once after BUSY_WAIT_SECONDS; a second one,
        or any other error, stops the run.
        """
        session = self.detail_session if detail else self.session
        for attempt in (1, 2):
            self._wait()
            try:
                response = session.request(method, url, data=data, timeout=60)
            except Exception as e:  # network error, timeout
                raise CollectorStoppedError(f"{method} {url} failed: {type(e).__name__}") from e
            finally:
                self._last = time.monotonic()
            if response.status_code in BUSY_STATUSES and attempt == 1:
                logger.warning("mdes_collect busy=%d waiting_s=%d", response.status_code,
                               BUSY_WAIT_SECONDS)
                self._sleep(BUSY_WAIT_SECONDS)
                continue
            break
        if response.status_code != 200:
            raise CollectorStoppedError(f"{method} {url} answered {response.status_code}")
        if _MAINTENANCE_RE.search(response.text[:20000]):
            raise CollectorStoppedError("the MDES site shows a maintenance page")
        return response.text

    def new_search(self) -> None:
        """Start a fresh browsing session (each search keeps its own session state)."""
        self.session.cookies.clear()


def search_newest(client: PoliteClient, letter: str, cutoff: date) -> Iterator[ListedJob]:
    """Statewide title search for one letter, newest first, until postings are older."""
    client.new_search()
    form_page = client.request("GET", BASE_URL + LOOKUP_PATH + "?orderBy=openDate&orderDir=desc")
    action = re.search(r'<form id="jobOrderLookupInfo"[^>]*action="([^"]+)"', form_page)
    if not action:
        raise CollectorStoppedError("the search form was not found")
    page = client.request("POST", BASE_URL + action.group(1).replace("&amp;", "&"), data={
        "orderBy": "openDate", "orderDir": "desc", "keyLen": "0", "searchType": "TITLE",
        "keyword": letter, "maxDistance": STATEWIDE, "_remoteOnly": "on",
    })
    number = 1
    while True:
        jobs, total = parse_results(page)
        if not jobs:
            if number > 1:
                # More pages were expected: the site ended the search session
                raise CollectorStoppedError(f"results page {number} for '{letter}' came back "
                                            "empty (the search session ended)")
            return
        for job in jobs:
            if job.posted and date.fromisoformat(job.posted) < cutoff:
                return
            yield job
        if total is not None and number * 10 >= total:
            return
        # Each page has a new step number in its links, and the site forgets old steps
        # (about 30 back), so the next page's link must come from the page just read
        page_link = re.search(r'href="([^"]*_eventId=page&(?:amp;)?page=)\d+', page)
        if not page_link:
            return
        number += 1
        page = client.request("GET", BASE_URL + page_link.group(1).replace("&amp;", "&")
                              + str(number))


# -- the collected file ------------------------------------------------------------------


class CollectionStore:
    """Collected postings in a JSON Lines file, one job per line, keyed by job ID."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.records: Dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    self.records[record["job_id"]] = record

    def __contains__(self, job_id: str) -> bool:
        return job_id in self.records

    def __len__(self) -> int:
        return len(self.records)

    def prune(self, posted_before: date) -> int:
        """Drop jobs posted before a date (rewrites the file). Returns how many."""
        old = [job_id for job_id, record in self.records.items()
               if (record.get("listed") or {}).get("posted")
               and date.fromisoformat(record["listed"]["posted"]) < posted_before]
        if not old:
            return 0
        for job_id in old:
            del self.records[job_id]
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for record in self.records.values():
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        temporary.replace(self.path)
        return len(old)

    def add(self, record: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.records[record["job_id"]] = record


@dataclass
class CollectReport:
    listed: int = 0
    new: int = 0
    pruned: int = 0
    already_had: int = 0
    requests: int = 0
    stopped: Optional[str] = None


def collect(client: PoliteClient, store: CollectionStore, *, window_days: int =
            DEFAULT_WINDOW_DAYS, max_jobs: int = DEFAULT_MAX_JOBS,
            letters=SEARCH_LETTERS, today: Optional[date] = None,
            on_progress: Optional[Callable[[CollectReport], None]] = None) -> CollectReport:
    """
    Add new postings from the last ``window_days`` to the store, newest first, at most
    ``max_jobs`` new ones this run. Jobs already in the store are not fetched again, and
    jobs posted more than EXPIRE_AFTER_DAYS ago are dropped from the store first.
    """
    today = today or datetime.now(timezone.utc).date()
    cutoff = today - timedelta(days=window_days)
    report = CollectReport()
    report.pruned = store.prune(today - timedelta(days=EXPIRE_AFTER_DAYS))
    seen = set()
    try:
        for letter in letters:
            for listed in search_newest(client, letter, cutoff):
                if listed.job_id in seen:
                    continue
                seen.add(listed.job_id)
                report.listed += 1
                if listed.job_id in store:
                    report.already_had += 1
                    continue
                if report.new >= max_jobs:
                    raise CollectorStoppedError(f"{max_jobs} new jobs collected (the cap)")
                detail = parse_detail(client.request(
                    "GET", JOB_URL.format(job_id=listed.job_id), detail=True))
                store.add({"job_id": listed.job_id, "listed": asdict(listed),
                           "detail": asdict(detail),
                           "collected_at": datetime.now(timezone.utc).isoformat()})
                report.new += 1
                if on_progress and report.new % 25 == 0:
                    report.requests = client.used
                    on_progress(report)
    except CollectorStoppedError as e:
        report.stopped = str(e)
        logger.warning("mdes_collect stopped: %s", e)
    report.requests = client.used
    return report


# -- turning collected postings into job records -------------------------------------------

_STATES = {"mississippi": "MS", "ms": "MS"}


def _location(listed: dict, detail: dict, places=None) -> Optional[str]:
    """ "City, MS" from the results item or the job address, else the nearest town."""
    city, state = listed.get("city"), listed.get("state")
    if city and state and city.lower() not in ("work at home", "us"):
        return f"{city}, {_STATES.get(state.lower(), state)}"
    address = [line.strip(" ,") for line in detail.get("address") or []]
    for line in address:
        match = re.match(r"^([A-Za-z .'-]+),?\s+(Mississippi|MS)\b", line)
        if match:
            return f"{match.group(1).strip()}, MS"
    if places is not None and detail.get("latitude") and detail.get("longitude"):
        nearest = places.nearest(detail["latitude"], detail["longitude"])
        if nearest:
            return f"{nearest.name}, MS"
    return None


# Description headings whose section lists what the job asks for. Real postings keep their
# qualifications inside the description; copying those sections into the requirements text
# lets the degree, experience, and license checks read them.
_REQUIRED_HEADING = re.compile(
    r"^(?:minimum |basic |required |essential |job )?(?:qualifications|requirements"
    r"|education(?: and experience| & experience)?|experience|(?:required )?skills"
    r"(?: and abilities| & abilities)?|knowledge,? skills,? (?:and|&) abilities"
    r"|what you(?:'|\u2019)ll need|what we(?:'|\u2019)re looking for|who you are"
    r"|licenses?(?: and certifications)?|certifications?)$", re.I)
_PREFERRED_HEADING = re.compile(
    r"^(?:preferred|desired|additional|bonus|nice to have)"
    r"(?: qualifications| skills| experience| education)?$", re.I)


def _heading(line: str) -> Optional[str]:
    """The heading text if a description line looks like a heading, else None."""
    raw = line.strip()
    text = raw.strip("*#").strip().rstrip(":").strip("*").strip()
    if not text or len(text) > 60:
        return None
    if raw.startswith(("**", "#")) or raw.endswith(":") or (text.isupper() and len(text) > 3):
        return text
    return None


def requirement_sections(description: Optional[str]) -> tuple:
    """(required text, preferred text) copied from qualification sections of a description."""
    required: List[str] = []
    preferred: List[str] = []
    current: Optional[List[str]] = None
    for line in (description or "").split("\n"):
        heading = _heading(line)
        if heading is not None:
            current = (required if _REQUIRED_HEADING.match(heading)
                       else preferred if _PREFERRED_HEADING.match(heading) else None)
            continue
        if current is not None and line.strip():
            current.append(line.strip())
    return "\n".join(required), "\n".join(preferred)


def _requirements(detail: dict) -> Optional[str]:
    lines = []
    required, preferred = requirement_sections(detail.get("description"))
    if required:
        lines.append(f"Required: {required}")
    if preferred:
        lines.append(f"Preferred: {preferred}")
    if detail.get("occupation"):
        lines.append(f"Occupation: {detail['occupation']}")
    if detail.get("pay_min") or detail.get("pay_max"):
        low, high = detail.get("pay_min"), detail.get("pay_max")
        unit = f" per {detail['pay_unit'].lower()}" if detail.get("pay_unit") else ""
        if low and high:
            lines.append(f"Pay: ${low:,.2f} to ${high:,.2f}{unit}")
        else:
            lines.append(f"Pay: ${(low or high):,.2f}{unit}")
    hours = detail.get("hours_per_week")
    if hours and hours[0].isdigit():
        lines.append(f"Work hours per week: {hours}")
    if (detail.get("drivers_license") or "").lower().startswith("required"):
        lines.append("Driver's license required.")
    if detail.get("minimum_age"):
        lines.append(f"Minimum age: {detail['minimum_age']}")
    return "\n".join(lines) or None


# Occupation names the feed still uses from the 2010 SOC, with the closest O*NET 2019
# occupation, chosen by name. The codes exist in the O*NET 31.0 catalog (see the tests), but
# some 2010 occupations were split, so a posting may belong to a neighboring code; not checked
# against the official 2010-to-2018 SOC crosswalk.
OLDER_OCCUPATION_CODES = {
    "software developers, applications": "15-1252.00",
    "software developers, systems software": "15-1252.00",
    "stock clerks and order fillers": "53-7065.00",
    "sales representatives, services, all other": "41-3091.00",
    "first-line supervisors of transportation and material-moving machine and vehicle "
    "operators": "53-1043.00",
    "combined food preparation and serving workers, including fast food": "35-3023.00",
    "medical records and health information technicians": "29-2072.00",
    "teacher assistants": "25-9042.00",
    "librarians": "25-4022.00",
    "painters, transportation equipment": "51-9124.00",
    "public relations and fundraising managers": "11-2032.00",
}


def _occupation_code(title: Optional[str]) -> Optional[str]:
    if not title:
        return None
    older = OLDER_OCCUPATION_CODES.get(title.strip().lower())
    if older:
        return older
    try:
        from jobconnect.occupations.onet_loader import get_catalog

        catalog = get_catalog()
    except Exception:  # catalog not downloaded
        return None
    wanted = title.strip().lower()
    for occupation in catalog.occupations.values():
        if occupation.title.lower() == wanted and occupation.code.endswith(".00"):
            return occupation.code
    return None


def to_raw_record(record: dict, places=None) -> dict:
    listed, detail = record["listed"], record["detail"]
    posted = listed.get("posted")
    posted_at = (datetime.fromisoformat(posted).replace(tzinfo=timezone.utc) if posted
                 else None)
    job_type = (detail.get("job_type") or listed.get("hours") or "").lower()
    full, part = "full" in job_type, "part" in job_type
    employment = ("full-or-part-time" if full and part else "full-time" if full
                  else "part-time" if part
                  else "temporary" if ("temporary" in job_type or "seasonal" in job_type)
                  else None)
    remote = listed.get("remote") or (listed.get("city") or "").lower() == "work at home"
    return {
        "source_job_id": record["job_id"],
        "title": detail.get("title") or listed.get("title"),
        "company": detail.get("company") or listed.get("company"),
        "location": _location(listed, detail, places),
        "description": detail.get("description"),
        "requirements": _requirements(detail),
        "soc_code": _occupation_code(detail.get("occupation")),
        "employment_type": employment,
        "remote_type": "remote" if remote else None,
        "apply_url": JOB_URL.format(job_id=record["job_id"]),
        "posted_at": posted_at.isoformat() if posted_at else None,
        "expires_at": ((posted_at + timedelta(days=EXPIRE_AFTER_DAYS)).isoformat()
                       if posted_at else None),
        "is_synthetic": False,
    }


class MdesWingsSource(JobSource):
    """Postings collected from the MDES job search (see ``collect``), read from the file."""

    name = "mdes"
    full_snapshot = False  # only the newest postings are collected

    def __init__(self, path: Path, page_size: int = 100):
        self.path = Path(path)
        self.page_size = page_size
        self._records: Optional[List[dict]] = None

    def _load(self) -> List[dict]:
        if self._records is None:
            if not self.path.exists():
                raise SourceFetchError(f"No collected MDES jobs at {self.path}. Run "
                                       "python scripts/collect_mdes.py first.")
            from jobconnect.jobs.places import default_places

            places = default_places()
            store = CollectionStore(self.path)
            self._records = [to_raw_record(r, places) for r in store.records.values()]
        return self._records

    def fetch_page(self, cursor: Optional[str] = None,
                   updated_since: Optional[datetime] = None) -> JobPage:
        records = self._load()
        start = int(cursor or 0)
        end = start + self.page_size
        return JobPage(records=records[start:end],
                       next_cursor=str(end) if end < len(records) else None)
