"""
Read what a job asks for, and check it against a resume profile.

Job side: skills (required, preferred, or only mentioned), minimum degree, minimum years of
experience, and licenses or certifications. Skills use the same extractor as resumes so the
names line up.

Each requirement check has one of three outcomes:
- met: the resume clearly shows it (licenses count only from its certifications section)
- not_met: the resume shows something that falls short (e.g. 1 year where 3 are asked)
- not_found: the resume does not mention it. This is not proof the person lacks it.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

from jobconnect.api.schemas import CandidateProfile, Education, JobPosting, RequirementCheck
from jobconnect.resumes.parse_profile import extract_skills

MET = "met"
NOT_MET = "not_met"
NOT_FOUND = "not_found"

# Score for each outcome. A missing degree or year count is often a parsing gap, so it
# counts as half; a required license that the resume never mentions counts as zero.
CHECK_SCORES = {
    ("degree", MET): 1.0, ("degree", NOT_FOUND): 0.5, ("degree", NOT_MET): 0.0,
    ("experience", MET): 1.0, ("experience", NOT_FOUND): 0.5,
    ("credential", MET): 1.0, ("credential", NOT_FOUND): 0.0,
    # A posting for current students: a resume with no studies in progress may just not say
    ("enrollment", MET): 1.0, ("enrollment", NOT_FOUND): 0.25, ("enrollment", NOT_MET): 0.0,
}

DEGREE_LEVELS = {0: "high school diploma", 1: "associate degree", 2: "bachelor's degree",
                 3: "master's degree", 4: "doctorate"}
_JOB_DEGREE_PATTERNS = [
    (4, r"\bph\.?d\b|\bdoctora"),
    # "master's", "masters", "master of", "master degree", but not "Master electrician" or
    # "Scrum Master"
    (3, r"\bmaster(?:['\u2019]?s\b|\s+(?:of|degree)\b)|\bMBA\b|\bMSN\b"),
    # "BS" and "BA" only in capitals, so ordinary words never count
    (2, r"\bbachelor'?s?\b(?: degree)?|\bBSN\b|\bfour-year degree|(?-i:\bB\.?[AS]\b)"),
    (1, r"\bassociate'?s? degree|\bassociate of\b|\bADN\b|\btwo-year degree"),
    (0, r"\bhigh school diploma\b|\bGED\b"),
]

_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10}
_NUMBER = r"(?:\d+|" + "|".join(_NUMBER_WORDS) + r")"
# "3 years", "Five (5) years", "3-5 years" or "2 to 4 years" (the lower number is the
# minimum), but not an age or schooling ("18 years old", "2 years of college")
_YEARS_RE = re.compile(
    r"\b(" + _NUMBER + r")(?:\s*\(\d+\))?(?:\s*(?:-|\u2013|to)\s*" + _NUMBER + r")?\+?\s*"
    r"(?:or more\s+)?(years?|yrs?|months?)\b"
    r"(?!\s+(?:old|of age|or older|(?:of\s+)?(?:college|coursework|school|university)))",
    re.IGNORECASE,
)
_NO_EXPERIENCE_RE = re.compile(r"\bno (?:prior )?experience (?:is )?(?:required|needed)", re.I)

# A label such as "Preferred:" or "Preferred Qualifications:" starts a part of the text
_SEGMENT_RE = re.compile(
    r"\b(required|requirements|preferred|nice to have|bonus|desired|plus)"
    r"(?:\s+(?:qualifications|skills|experience|requirements))?\s*:",
    re.IGNORECASE,
)
_PREFERRED_LABELS = {"preferred", "nice to have", "bonus", "desired", "plus"}


@dataclass(frozen=True)
class Credential:
    """A license or certification: how a job asks for it and how a resume shows it."""

    name: str
    job_pattern: str
    resume_pattern: str


CREDENTIALS = [
    Credential("RN license", r"\bRN license|\bregistered nurse license|\bRN\b",
               r"\bRN\b|\bregistered nurse\b"),
    Credential("LPN license", r"\bLPN\b|\blicensed practical nurse", r"\bLPN\b|licensed practical"),
    Credential("CDL", r"\bCDL\b", r"\bCDL\b"),
    Credential("Hazmat endorsement", r"\bhazmat endorsement", r"\bhazmat\b"),
    Credential("DOT medical card", r"\bDOT medical card", r"\bDOT medical card"),
    Credential("BLS certification", r"\bBLS\b", r"\bBLS\b|basic life support"),
    Credential("ACLS certification", r"\bACLS\b", r"\bACLS\b"),
    Credential("CPR certification", r"\bCPR\b", r"\bCPR\b"),
    Credential("CPA license", r"\bCPA\b", r"\bCPA\b"),
    Credential("Forklift certification", r"\bforklift certification|\bcertified forklift",
               r"\bforklift certif|\bcertified forklift"),
    Credential("EPA 608 certification", r"\bEPA (?:Section )?608", r"\bEPA (?:Section )?608"),
    Credential("OSHA 10 card", r"\bOSHA 10\b", r"\bOSHA 10\b"),
    Credential("Journeyman electrician license",
               r"\bjourneyman (?:electrician|wireman|electrical)|\belectrical journeyman",
               r"\bjourneyman (?:electrician|wireman|electrical)|\belectrical journeyman"),
    Credential("Teaching license",
               r"\beducator license|\bteaching license|\bteacher (?:license|certification)"
               r"|\bsecondary \w+ license",
               r"\beducator license|\bteaching license|\bteacher (?:license|certification)"),
    Credential("Social work license", r"\bsocial work license|\bLSW\b|\bLMSW\b|\bLCSW\b",
               r"\bsocial work license|\bLSW\b|\bLMSW\b|\bLCSW\b"),
    Credential("Pharmacy technician registration", r"\bboard of pharmacy|\bPTCB\b",
               r"\bpharmacy technician\b.*\b(?:registration|registered|license)|\bPTCB\b"),
    Credential("Medical assistant certification", r"\bCMA\b|\bRMA\b", r"\bCMA\b|\bRMA\b"),
    Credential("Security+ certification", r"\bSecurity\+", r"\bSecurity\+"),
    Credential("CompTIA A+ certification", r"\bCompTIA A\+", r"\bCompTIA A\+"),
    Credential("ASE certification", r"\bASE\b", r"\bASE\b"),
    Credential("Food handler card", r"\bfood handler", r"\bfood handler|\bServSafe\b"),
    Credential("Driver's license", r"\bdriver'?s license", r"\bdriver'?s license|\bCDL\b"),
    # Read only in welding postings; elsewhere "AWS" is Amazon Web Services
    Credential("AWS welding certification", r"\bAWS certification", r"\bAWS certifi"),
]
_WELDING_ONLY = {"AWS welding certification"}


@dataclass
class JobRequirements:
    """What one job posting asks for."""

    required_skills: List[str] = field(default_factory=list)
    preferred_skills: List[str] = field(default_factory=list)
    mentioned_skills: List[str] = field(default_factory=list)  # description only
    min_degree: Optional[int] = None
    degree_strict: bool = True  # False when "or equivalent experience" is accepted
    min_years: Optional[float] = None
    credentials: List[str] = field(default_factory=list)
    preferred_credentials: List[str] = field(default_factory=list)
    # The applicant must be a current student ("Currently pursuing a bachelor's or master's
    # degree"); levels are the degrees they may be studying for, empty when not named
    student_required: bool = False
    student_levels: List[int] = field(default_factory=list)


def split_requirements(text: Optional[str]) -> Tuple[str, str]:
    """Split requirement text into (required, preferred) parts using labels like 'Preferred:'."""
    if not text:
        return "", ""
    required, preferred = [], []
    matches = list(_SEGMENT_RE.finditer(text))
    if not matches:
        return text, ""
    if matches[0].start() > 0:
        required.append(text[: matches[0].start()])
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunk = text[match.end():end]
        (preferred if match.group(1).lower() in _PREFERRED_LABELS else required).append(chunk)
    return " ".join(required).strip(), " ".join(preferred).strip()


def _sentences(text: str) -> List[str]:
    return [s for s in re.split(r"(?<=[.;])\s+|\n", text) if s.strip()]


# "or equivalent experience", "Bachelor's degree (or commensurate experience)", "or 4 years of
# related experience": experience can stand in for the degree
_DEGREE_SUBSTITUTE_RE = re.compile(
    r"\bequivalent\b|\bcommensurate\b|\bin lieu of\b|\bcombination of (?:education|training)"
    r"|\bor (?:\w+ ){0,3}" + _NUMBER + r"\+? years? of (?:\w+ ){0,3}experience\b",
    re.IGNORECASE)
# Sentences that name a degree without asking the applicant to hold one: students still
# working on it ("Currently pursuing a bachelor's", "Bachelor's Degree In Progress"), and
# education benefits ("programs range from high school completion to bachelor's degrees")
_DEGREE_NOT_HELD_RE = re.compile(
    r"\bpursuing\b|\bin progress\b|\bcurrently enrolled\b|\benrolled (?:in|as)\b"
    r"|\bworking toward|\bprograms range\b|\btuition\b|\beducation(?:al)? assistance\b",
    re.IGNORECASE)


# A sentence asking the applicant to be a current student: a line or bullet that starts
# "Currently pursuing a bachelor's degree" or "Currently enrolled as a Freshman, Sophomore, or
# Junior", "Must be enrolled in a nursing program", or "Bachelor's Degree In Progress". Not
# "students enrolled in the program" (the people served) or "...or currently enrolled in
# college" (one option among others).
_ENROLLED_RE = re.compile(
    r"(?:^\s*|[:\u2022*+\u2013-]\s*|\bmust\s+be\s+|\bshould\s+be\s+)(?:currently\s+)?"
    r"(?:pursuing|enrolled\s+(?:in|as|at)|working\s+toward)\b"
    r"|\bdegree\s+in\s+progress\b"
    r"|\bcurrent(?:ly)?\s+(?:an?\s+)?(?:undergraduate|graduate|college)\s+student",
    re.IGNORECASE | re.MULTILINE)
_SCHOOLING_RE = re.compile(
    r"\b(?:degree|program|college|university|undergraduate|graduate|freshman|sophomore"
    r"|junior|senior|student)\b", re.IGNORECASE)
_UNDERGRADUATE_RE = re.compile(r"\bundergraduate\b|\bfreshman\b|\bsophomore\b|\bjunior\b",
                               re.IGNORECASE)
_GRADUATE_RE = re.compile(r"\bgraduate (?:degree|program|student|school)", re.IGNORECASE)
# Not a student-only posting: a benefit ("tuition help"), or students and others alike
# ("currently pursuing or recently completed", "students are encouraged to apply")
_BENEFIT_RE = re.compile(
    r"\bprograms range\b|\btuition\b|\beducation(?:al)? assistance\b|\brecent(?:ly)? "
    r"(?:graduate|grad|completed|graduated|earned)|\bencouraged\b|\bwelcome\b",
    re.IGNORECASE)
STUDENT_NAMES = {1: "associate", 2: "bachelor's", 3: "master's", 4: "PhD"}


def _enrollment(text: str) -> Tuple[bool, List[int]]:
    """Whether the text asks for current students, and the degree levels they may study for."""
    required, levels = False, set()
    for sentence in _sentences(text):
        if (not _ENROLLED_RE.search(sentence) or not _SCHOOLING_RE.search(sentence)
                or _BENEFIT_RE.search(sentence)):
            continue
        required = True
        levels.update(lvl for lvl, pat in _JOB_DEGREE_PATTERNS
                      if lvl > 0 and re.search(pat, sentence, re.I))
        if _UNDERGRADUATE_RE.search(sentence):
            levels.add(2)
        if _GRADUATE_RE.search(sentence) and not levels - {2}:
            levels.update({3, 4})
    return required, sorted(levels)


def student_text(levels: Sequence[int]) -> str:
    """"current master's or PhD student", or "current student" when no degree is named."""
    names = [STUDENT_NAMES[level] for level in levels if level in STUDENT_NAMES]
    if not names:
        return "current student"
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
    return f"current {joined} student"


def _min_degree(text: str) -> Tuple[Optional[int], bool]:
    levels: List[int] = []
    strict = True
    for sentence in _sentences(text):
        if _DEGREE_NOT_HELD_RE.search(sentence):
            continue
        found = [lvl for lvl, pat in _JOB_DEGREE_PATTERNS if re.search(pat, sentence, re.I)]
        if found:
            levels.append(min(found))  # "ADN or BSN" -> the lower one is enough
            if _DEGREE_SUBSTITUTE_RE.search(sentence):
                strict = False
    return (min(levels) if levels else None), strict


def _min_years(text: str) -> Optional[float]:
    if _NO_EXPERIENCE_RE.search(text):
        return None
    values = []
    for match in _YEARS_RE.finditer(text):
        raw, unit = match.group(1).lower(), match.group(2).lower()
        number = float(_NUMBER_WORDS[raw]) if raw in _NUMBER_WORDS else float(raw)
        values.append(number / 12 if unit.startswith("month") else number)
    return max(values) if values else None


def _credentials(text: str, welding_job: bool = True) -> List[str]:
    found = []
    for credential in CREDENTIALS:
        if credential.name in _WELDING_ONLY and not welding_job:
            continue
        for match in re.finditer(credential.job_pattern, text, re.IGNORECASE):
            before = text[max(0, match.start() - 25):match.start()]
            if re.search(r"\bno\s+(?:[\w-]+\s+){0,2}$", before, re.IGNORECASE):
                continue  # "No CDL required"
            found.append(credential.name)
            break
    # "RN license" also matches the bare "RN" pattern; keep one entry per credential
    return list(dict.fromkeys(found))


# Parts of a posting about the employer rather than the job. Skills named there ("our
# workforce includes machine learning experts", "contact our Talent Acquisition team") are
# not asked of the applicant, so they are left out when reading the job's skills.
_BOILERPLATE_HEADING_RE = re.compile(
    r"^(?:about\b(?!\s+(?:the\s+|this\s+|our\s+)?(?:role|job|position|opportunity|you\b|team|work"
    r"|internship|program))|who we are|our (?:company|story|mission|culture|values)"
    r"|why (?:join|work)"
    r"|life at\b|working at\b|benefits|perks|what we offer|compensation|pay (?:range|transparency)"
    r"|salary|equal (?:employment )?opportunity|eeo\b|diversity|accommodations?\b"
    r"|disclaimer|privacy)", re.IGNORECASE)
_BOILERPLATE_SENTENCE_RE = re.compile(
    r"equal (?:employment )?opportunity|\bEEO\b|without regard to|regardless of"
    r"|reasonable accommodation|accommodation requests?|talent acquisition|recruit(?:er|ing) team"
    r"|\bE-Verify\b|401\s*\(?k\)?|paid time off|\bPTO\b|benefits (?:include|package)"
    r"|(?:health|medical),? dental|pay transparency|(?:salary|pay|compensation) range"
    r"|\bis an? (?:leading|global|premier|world)|\bfounded in\b|headquartered"
    r"|\bFortune \d+|workforce includes|our mission\b|we believe\b",
    re.IGNORECASE)
_HEADING_RE = re.compile(r"\*\*([^*\n]{2,60})\*\*|^[ \t]*([A-Z][^.!?\n]{1,50}?):?[ \t]*$",
                         re.MULTILINE)
_COMPANY_SKIP = {"the", "a", "an", "confidential", "employer", "company", "inc", "llc"}


def _company_name(company: Optional[str]) -> Optional[str]:
    """The employer's first word, for spotting sentences about it ("HII's workforce ...")."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9&+]*", company or "")
    first = words[0] if words else ""
    return first if len(first) >= 3 and first.lower() not in _COMPANY_SKIP else None


def job_skill_text(description: Optional[str], company: Optional[str] = None) -> str:
    """
    The description without its parts about the employer: sections under headings such as
    "About us", "Benefits", or "Equal Opportunity", and sentences about benefits, equal
    opportunity, accommodation or recruiting contacts, or the company itself.
    """
    text = description or ""
    if not text:
        return ""
    # Cut the text at headings ("**Our company**", or a short line of its own) and drop
    # the sections whose heading is about the employer
    kept, start, skip = [], 0, False
    for match in _HEADING_RE.finditer(text):
        if not skip:
            kept.append(text[start:match.start()])
        heading = (match.group(1) or match.group(2) or "").strip()
        skip = bool(_BOILERPLATE_HEADING_RE.match(heading))
        if not skip:
            # A short line can be a list item ("Python"), so a kept heading stays in the text
            kept.append(f"\n{heading}\n")
        start = match.end()
    if not skip:
        kept.append(text[start:])
    name = _company_name(company)
    about_company = (re.compile(rf"^(?:at\s+)?{re.escape(name)}\b", re.IGNORECASE)
                     if name else None)
    sentences = []
    # Whole sentences (not split at ";"), so a list inside a company sentence goes with it
    for sentence in re.split(r"(?<=[.!?])\s+|\n", " ".join(kept)):
        stripped = sentence.strip(" *-+\u2022\t")
        if not stripped:
            continue
        if _BOILERPLATE_SENTENCE_RE.search(stripped):
            continue
        if about_company and about_company.match(stripped):
            continue
        sentences.append(stripped)
    return " ".join(sentences)


_NEGATED_RE = re.compile(r"\bno\s+(?:[\w'-]+\s+){0,3}?(?:required|needed)\b", re.IGNORECASE)


def _skills_in(text: str, welding_job: bool) -> List[str]:
    """Skills in job text, ignoring negated phrases such as "No CDL required"."""
    if not text:
        return []
    text = _NEGATED_RE.sub(" ", text)
    if welding_job:
        # In welding postings "AWS" is the American Welding Society, not Amazon Web Services
        text = re.sub(r"\bAWS\b", "American Welding Society", text)
    return extract_skills(text)


# job id -> (fingerprint of the job's text, its requirements). Reading a posting's
# requirements takes milliseconds and every request ranks every job, so each posting is read
# once and again only when its text changes. One entry per job, so it grows with the job
# table and never silently drops entries the way a size-bounded cache would.
_REQUIREMENTS_CACHE: Dict[str, Tuple[int, "JobRequirements"]] = {}


# In a description, years count only next to "experience" ("5+ years of experience",
# "Experience: one (1) year"), and not in sentences about the employer ("we have 30 years
# of experience") or about what is only preferred
_DESCRIPTION_YEARS_RE = re.compile(
    _YEARS_RE.pattern + r"(?:\s+[\w/&,()-]+){0,6}?\s+experience\b"
    r"|\bexperience\s*(?:required)?\s*:?\s*(?:a\s+)?(?:minimum\s+of\s+)?(?:at\s+least\s+)?"
    + _YEARS_RE.pattern
    # "Minimum of 8 years with BS/BA", "10+ years with an MBA": years tied to a degree. "MS"
    # alone is left out ("MS Office", Mississippi)
    + r"|" + _YEARS_RE.pattern + r"\s+with\s+(?:an?\s+)?(?:a\s+)?"
    r"(?:(?-i:BS|BA|B\.S\.|B\.A\.|MBA|MS/|MA/)|ph\.?d\b|bachelor|master|doctora|associate)",
    re.IGNORECASE)
_PREFERRED_PART_RE = re.compile(
    r"\b(?:preferred|desired|nice[- ]to[- ]have|bonus|additional)\s+(?:qualifications|skills"
    r"|experience|requirements)\b|\bnice to have\b", re.IGNORECASE)
_NOT_ASKED_RE = re.compile(r"\b(?:we|our|us|preferred|prefer|ideally|plus|bonus)\b",
                           re.IGNORECASE)
# Higher numbers in a description are about something else ("40 years of service")
_MAX_DESCRIPTION_YEARS = 15


def _asked_text(skill_text: str) -> str:
    """The description (already without the employer's parts) without what is only preferred."""
    preferred = _PREFERRED_PART_RE.search(skill_text)
    return skill_text[:preferred.start()] if preferred else skill_text


def _asked_sentences(text: str) -> List[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+|\s\+\s", text) if not _NOT_ASKED_RE.search(s)]


def _years_asked(skill_text: str) -> Optional[float]:
    text = _asked_text(skill_text)
    if _NO_EXPERIENCE_RE.search(text):
        return None
    values = []
    for sentence in _asked_sentences(text):
        for match in _DESCRIPTION_YEARS_RE.finditer(sentence):
            years = _min_years(match.group(0))
            # "0 to 6 months" sets no minimum
            if years and years <= _MAX_DESCRIPTION_YEARS:
                values.append(years)
    return max(values) if values else None


def _degree_asked(skill_text: str) -> Tuple[Optional[int], bool]:
    return _min_degree("\n".join(_asked_sentences(_asked_text(skill_text))))


def description_years(description: Optional[str], company: Optional[str] = None
                      ) -> Optional[float]:
    """Years of experience a description asks for, or None if it states none clearly."""
    return _years_asked(job_skill_text(description, company))


def description_degree(description: Optional[str], company: Optional[str] = None
                       ) -> Tuple[Optional[int], bool]:
    """The lowest degree a description asks for, and whether it is strict (no equivalent)."""
    return _degree_asked(job_skill_text(description, company))


def parse_job_requirements(job: JobPosting) -> JobRequirements:
    """
    Extract what a job asks for from its requirements and description.

    The result is cached and shared between requests: callers must not modify it.
    """
    fingerprint = hash((job.title, job.company, job.description, job.requirements))
    cached = _REQUIREMENTS_CACHE.get(job.id)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    requirements = _read_job_requirements(job)
    _REQUIREMENTS_CACHE[job.id] = (fingerprint, requirements)
    return requirements


def warm_requirements_cache(jobs: Sequence[JobPosting]) -> None:
    """Read every job's requirements now, so the first request after startup is not slow."""
    for job in jobs:
        parse_job_requirements(job)


_PREFERRED_WORD_RE = re.compile(r"\b(?:preferred|prefer|ideally|a plus|desired|desirable)\b",
                                re.IGNORECASE)

# Lines the MDES feed adds to the requirements text that describe the posting rather than ask
# anything of the applicant ("Occupation: Customer Service Representatives" is not a
# required skill)
_POSTING_FACTS_RE = re.compile(
    r"^[ \t]*(?:Occupation|Pay|Work hours per week|Minimum age)[ \t]*:.*$\n?",
    re.IGNORECASE | re.MULTILINE)


def _read_job_requirements(job: JobPosting) -> JobRequirements:
    """Extract what a job asks for from its requirements and description (uncached)."""
    asked = _POSTING_FACTS_RE.sub("", job.requirements or "")
    required_text, preferred_text = split_requirements(asked)
    welding_job = bool(re.search(r"\bweld", f"{job.title} {job.description or ''}", re.I))
    required_skills = _skills_in(required_text, welding_job)
    preferred_skills = [
        s for s in _skills_in(preferred_text, welding_job) if s not in required_skills
    ]
    known = set(required_skills) | set(preferred_skills)
    skill_text = job_skill_text(job.description, job.company)
    mentioned = [s for s in _skills_in(skill_text, welding_job) if s not in known]

    # "3 years of experience is preferred" inside the requirements is not a minimum
    must_text = "\n".join(s for s in _sentences(required_text) if not _PREFERRED_WORD_RE.search(s))
    min_degree, strict = _min_degree(must_text)
    if min_degree is None:
        min_degree, strict = _degree_asked(skill_text)
    credentials = _credentials(required_text, welding_job)
    min_years = _min_years(must_text)
    if min_years is None:
        min_years = _years_asked(skill_text)
    student_required, student_levels = _enrollment(must_text)
    if not student_required:
        student_required, student_levels = _enrollment(
            "\n".join(_asked_sentences(_asked_text(skill_text))))
    return JobRequirements(
        required_skills=required_skills,
        preferred_skills=preferred_skills,
        mentioned_skills=mentioned,
        min_degree=min_degree,
        degree_strict=strict,
        min_years=min_years,
        credentials=credentials,
        preferred_credentials=[c for c in _credentials(preferred_text, welding_job)
                               if c not in credentials],
        student_required=student_required,
        student_levels=student_levels,
    )


# -- resume side ---------------------------------------------------------------


def degree_level(degree: Optional[str]) -> Optional[int]:
    """0 (high school) to 4 (doctorate) for a degree name, or None if it is not one."""
    name = (degree or "").lower()
    short = name.replace(".", "").strip()
    if "phd" in name or "doctor" in name or short in {"pharmd", "dnp", "dpt", "edd"}:
        return 4
    if "master" in name or short in {"mba", "msn"}:
        return 3
    if "bachelor" in name or short in {"bsn", "bs", "ba"}:
        return 2
    if "associate" in name or short in {"adn", "asn", "aas", "aa", "as"}:
        return 1
    if "high school" in name or name == "ged":
        return 0
    return None


# What studying for a degree shows was finished before it: a high school diploma for an
# associate or bachelor's, a bachelor's for a master's or doctorate
_LEVEL_BEFORE = {0: 0, 1: 0, 2: 0, 3: 2, 4: 2}


def resume_degree_level(profile: CandidateProfile) -> Optional[int]:
    """
    Highest finished degree level in the resume, or None if no education was found. A
    degree still in progress counts as the level before it (a bachelor's student has a high
    school diploma).
    """
    levels = []
    for education in profile.education:
        level = degree_level(education.degree)
        if level is not None:
            levels.append(_LEVEL_BEFORE[level] if education.in_progress else level)
    return max(levels) if levels else None


def resume_studying(profile: CandidateProfile) -> Optional[Education]:
    """The highest degree the resume shows still in progress, or None."""
    studying = [(degree_level(e.degree), e) for e in profile.education if e.in_progress]
    studying = [(level, e) for level, e in studying if level is not None]
    return max(studying, key=lambda item: item[0])[1] if studying else None


def resume_years(profile: CandidateProfile) -> Optional[float]:
    """Total years across jobs with known dates, or None if no job had dates."""
    years = [e.years for e in profile.experience if e.years is not None and e.years >= 0]
    return round(sum(years), 1) if years else None


def _resume_credential_text(profile: CandidateProfile) -> str:
    # Only the resume's certifications or licenses section. Skills can come from prose
    # ("analyzed BLS wage data", "studying for Security+") and job titles prove nothing.
    return "\n".join(profile.certifications)


def check_requirements(
    requirements: JobRequirements, profile: CandidateProfile
) -> List[RequirementCheck]:
    """Compare a job's hard requirements with the resume."""
    checks: List[RequirementCheck] = []

    if requirements.min_degree is not None:
        wanted = DEGREE_LEVELS[requirements.min_degree]
        have = resume_degree_level(profile)
        studying = resume_studying(profile)
        studying_level = degree_level(studying.degree) if studying else None
        # Finishing within about a year: close enough for entry-level jobs that start later
        studying_soon = False
        if (studying_level is not None and studying_level >= requirements.min_degree
                and (have is None or have < requirements.min_degree)):
            studying_soon = bool(studying.year and studying.year <= date.today().year + 1)
            # Working toward it: not met yet, and the detail says when it is expected
            status = NOT_MET
            when = f", expected {studying.year}" if studying.year else ""
            detail = (f"Asks for {_article(wanted)} {wanted}; the resume shows "
                      f"{_degree(studying_level)} in progress{when}.")
            if not requirements.degree_strict:
                detail += " Equivalent experience is accepted."
        elif have is None:
            status = NOT_FOUND
            detail = f"Asks for {_article(wanted)} {wanted}; no education was found in the resume."
        elif have >= requirements.min_degree:
            status = MET
            detail = f"Asks for {_article(wanted)} {wanted}; the resume lists {_degree(have)}."
        else:
            status = NOT_MET
            detail = f"Asks for {_article(wanted)} {wanted}; the resume lists {_degree(have)}."
            if not requirements.degree_strict:
                detail += " Equivalent experience is accepted."
        score = CHECK_SCORES[("degree", status)]
        if status == NOT_MET and not requirements.degree_strict:
            score = 0.5
        elif status == NOT_MET and studying_soon:
            score = 0.5
        checks.append(RequirementCheck(kind="degree", name=wanted, status=status,
                                       detail=detail, score=score))

    if requirements.min_years is not None:
        wanted_years = requirements.min_years
        wanted = _format_years(wanted_years)
        have = resume_years(profile)
        if have is None:
            status, score = NOT_FOUND, CHECK_SCORES[("experience", NOT_FOUND)]
            detail = f"Asks for {wanted} of experience; no job dates were found in the resume."
        elif have >= wanted_years:
            status, score = MET, 1.0
            detail = f"Asks for {wanted} of experience; the resume shows about {have:g} years."
        else:
            status, score = NOT_MET, round(max(0.0, have / wanted_years), 3)
            detail = f"Asks for {wanted} of experience; the resume shows about {have:g} years."
        checks.append(RequirementCheck(kind="experience", name=f"{wanted} of experience",
                                       status=status, detail=detail, score=score))

    if requirements.student_required:
        wanted = student_text(requirements.student_levels)
        studying = resume_studying(profile)
        level = degree_level(studying.degree) if studying else None
        if studying is None:
            status = NOT_FOUND
            detail = f"Asks for a {wanted}; no studies in progress were found in the resume."
        else:
            status = (MET if not requirements.student_levels
                      or level in requirements.student_levels else NOT_MET)
            detail = f"Asks for a {wanted}; the resume shows {_degree(level)} in progress."
        checks.append(RequirementCheck(kind="enrollment", name=wanted[0].upper() + wanted[1:],
                                       status=status, detail=detail,
                                       score=CHECK_SCORES[("enrollment", status)]))

    resume_text = _resume_credential_text(profile)
    by_name = {c.name: c for c in CREDENTIALS}
    for name in requirements.credentials:
        found = re.search(by_name[name].resume_pattern, resume_text, re.IGNORECASE)
        status = MET if found else NOT_FOUND
        detail = (
            f"Requires {_article(name)} {name}; the resume lists it under certifications."
            if found else
            f"Requires {_article(name)} {name}; it was not found in the resume's certifications."
        )
        checks.append(RequirementCheck(kind="credential", name=name, status=status,
                                       detail=detail, score=CHECK_SCORES[("credential", status)]))
    return checks


def requirements_score(checks: Sequence[RequirementCheck]) -> Optional[float]:
    """Average of the check scores, or None when the job states no hard requirements."""
    if not checks:
        return None
    return round(sum(c.score for c in checks) / len(checks), 3)


# Like the skill share, a requirements score built on one or two checks is weak evidence:
# "asks for 1 year of experience" is met by almost any resume. For ranking, the score starts
# from a neutral 0.5 worth two checks, so one met check ranks at 0.67 and four at 0.83.
# Measured on graded matches for the sample resumes (docs/RANKING_EVAL.md).
REQUIREMENTS_PRIOR = 0.5
REQUIREMENTS_PRIOR_WEIGHT = 2.0


def requirements_rank_score(checks: Sequence[RequirementCheck]) -> Optional[float]:
    """The requirements score used for ranking, or None when the job states none."""
    if not checks:
        return None
    return round((sum(c.score for c in checks) + REQUIREMENTS_PRIOR * REQUIREMENTS_PRIOR_WEIGHT)
                 / (len(checks) + REQUIREMENTS_PRIOR_WEIGHT), 3)


@dataclass
class SkillComparison:
    matched_required: List[str]
    matched_preferred: List[str]
    missing_required: List[str]
    missing_preferred: List[str]
    score: Optional[float]  # share of the job's skills found; None if it lists none
    # The value used for ranking: the share pulled toward neutral when there is little
    # evidence, and neutral when the job lists no skills (see SKILL_PRIOR)
    rank_score: float = 0.5


# Required skills count twice as much as preferred ones; skills only mentioned in the
# description count half as much as preferred
SKILL_WEIGHTS = {"required": 2.0, "preferred": 1.0, "mentioned": 0.5}

# Little evidence is weak evidence. For ranking, the skill share starts from a neutral 0.5
# worth one required skill, so "1 of 1 skill" ranks near 0.6 and not as a perfect match,
# "6 of 6 required" ranks at 0.93, and a job with no readable skills ranks at 0.5 instead of
# on the meaning score alone.
SKILL_PRIOR = 0.5
SKILL_PRIOR_WEIGHT = SKILL_WEIGHTS["required"]


def compare_skills(requirements: JobRequirements, profile: CandidateProfile) -> SkillComparison:
    """Which of the job's skills appear in the resume. Score is None if the job lists none."""
    have = {s.lower() for s in profile.skills}

    def split(skills: List[str]) -> Tuple[List[str], List[str]]:
        found = [s for s in skills if s.lower() in have]
        return found, [s for s in skills if s.lower() not in have]

    matched_req, missing_req = split(requirements.required_skills)
    matched_pref, missing_pref = split(requirements.preferred_skills)
    matched_ment, _ = split(requirements.mentioned_skills)

    total = (SKILL_WEIGHTS["required"] * len(requirements.required_skills)
             + SKILL_WEIGHTS["preferred"] * len(requirements.preferred_skills)
             + SKILL_WEIGHTS["mentioned"] * len(requirements.mentioned_skills))
    matched = (SKILL_WEIGHTS["required"] * len(matched_req)
               + SKILL_WEIGHTS["preferred"] * len(matched_pref)
               + SKILL_WEIGHTS["mentioned"] * len(matched_ment))
    return SkillComparison(
        matched_required=matched_req,
        matched_preferred=matched_pref + matched_ment,
        missing_required=missing_req,
        missing_preferred=missing_pref,
        score=round(matched / total, 3) if total else None,
        rank_score=round((matched + SKILL_PRIOR_WEIGHT * SKILL_PRIOR)
                         / (total + SKILL_PRIOR_WEIGHT), 3),
    )


def _format_years(years: float) -> str:
    if years < 1:
        months = round(years * 12)
        return f"{months} month" + ("s" if months != 1 else "")
    return f"{years:g} year" + ("s" if years != 1 else "")


def _degree(level: int) -> str:
    name = DEGREE_LEVELS[level]
    return f"{_article(name)} {name}"


def _article(name: str) -> str:
    return "an" if name[0].lower() in "aeiou" or name.startswith(("RN", "LPN")) else "a"
