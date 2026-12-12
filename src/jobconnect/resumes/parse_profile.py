"""
Structured resume parsing to extract candidate profile information.

This module provides a rule-based baseline parser with optional LLM enhancement.
Public API maintains backward compatibility while supporting parser abstraction.
"""

import os
import re
from datetime import date
from functools import lru_cache
from typing import List, Optional, Tuple

from jobconnect.api.schemas import CandidateProfile, Education, Experience
from jobconnect.config import settings
from jobconnect.resumes.parser_interface import ResumeParser

# Common technical skills to look for
COMMON_SKILLS = {
    # Programming languages
    "python", "java", "javascript", "typescript", "c++", "c#", "ruby", "php", "go", "rust",
    "swift", "kotlin", "scala", "r", "matlab", "perl", "shell", "bash",

    # Web technologies
    "html", "css", "react", "angular", "vue", "node.js", "express", "django", "flask",
    "fastapi", "spring", "asp.net", "jquery", "bootstrap", "tailwind",

    # Databases
    "sql", "mysql", "postgresql", "mongodb", "redis", "elasticsearch", "oracle",
    "sqlite", "cassandra", "dynamodb", "mariadb",

    # Data & ML
    "pandas", "numpy", "scikit-learn", "tensorflow", "pytorch", "keras", "spark",
    "hadoop", "machine learning", "deep learning", "nlp", "computer vision",

    # Cloud & DevOps
    "aws", "azure", "gcp", "docker", "kubernetes", "jenkins", "git", "github",
    "gitlab", "ci/cd", "terraform", "ansible", "linux", "unix",

    # Data visualization & BI
    "tableau", "power bi", "excel", "matplotlib", "seaborn", "plotly", "d3.js",

    # Other tools
    "jira", "confluence", "slack", "vs code", "jupyter", "agile", "scrum",

    # Healthcare
    "patient care", "patient education", "medication administration", "vital signs",
    "wound care", "electronic health records", "ehr", "phlebotomy", "infection control",
    "bls", "acls", "cpr", "first aid",

    # Driving, warehouse, and logistics
    "cdl", "hazmat", "tractor-trailer", "route planning", "forklift", "pallet jack",
    "shipping and receiving", "inventory management", "order picking",

    # Skilled trades and manufacturing
    "welding", "smaw", "fcaw", "gmaw", "mig welding", "tig welding", "blueprint reading",
    "read blueprints", "reading blueprints", "national electrical code", "hvac", "epa 608",
    "epa section 608",
    "preventive maintenance", "power tools", "hand tools", "osha 10", "osha 30", "ase",

    # Office, finance, retail, and service
    "customer service", "data entry", "microsoft office", "microsoft word",
    "microsoft outlook", "quickbooks", "bookkeeping", "payroll", "accounts payable",
    "accounts receivable", "cash handling", "point of sale", "food safety",
    "food preparation", "servsafe",

    # Education, social services, and IT support
    "lesson planning", "classroom management", "case management", "crisis intervention",
    "active directory", "help desk", "security+", "comptia a+",

    # Office, management, and sales (multi-word phrases, so ordinary prose rarely matches)
    "microsoft excel", "microsoft powerpoint", "microsoft access", "project management",
    "account management", "business development", "lead generation", "cold calling",
    "contract negotiation", "strategic planning", "budget management", "event planning",
    "public relations", "market research", "social media", "digital marketing",
    "email marketing", "seo", "crm", "salesforce", "conflict resolution", "staff training",
    "team leadership", "office administration", "record keeping", "calendar management",

    # Finance, accounting, banking, and insurance
    "general ledger", "financial reporting", "financial analysis", "account reconciliation",
    "bank reconciliation", "budgeting", "forecasting", "auditing", "tax preparation",
    "billing", "invoicing", "gaap", "sap", "peachtree", "risk management", "underwriting",
    "loan processing",

    # Human resources
    "recruiting", "onboarding", "employee relations", "benefits administration",
    "performance management", "talent acquisition", "hris",

    # Healthcare and fitness
    "medical terminology", "medical billing", "medical coding", "icd-10", "hipaa",
    "medical records", "patient scheduling", "iv therapy", "home health",
    "physical therapy", "personal training", "group fitness", "strength training",

    # Food service and hospitality
    "menu planning", "food handling", "catering", "kitchen management", "food cost",

    # Construction, manufacturing, and quality
    "carpentry", "plumbing", "drywall", "roofing", "electrical wiring", "heavy equipment",
    "construction management", "lockout/tagout", "lean manufacturing", "six sigma",
    "quality control", "quality assurance", "iso 9001", "autocad", "solidworks", "cnc",
    "machining", "soldering",

    # Teaching
    "curriculum development", "special education", "differentiated instruction",
    "behavior management",

    # Design, media, and legal
    "adobe photoshop", "photoshop", "adobe illustrator", "indesign", "adobe creative suite",
    "graphic design", "video editing", "photography", "copywriting", "web design",
    "legal research", "litigation", "legal writing", "westlaw", "lexisnexis",

    # Vehicles, aviation, agriculture, and retail
    "aircraft maintenance", "auto repair", "crop production", "pesticide application",
    "merchandising", "visual merchandising", "loss prevention", "sewing",
}

# Different spellings of the same skill, reported under one name
SKILL_CANONICAL = {
    "ehr": "electronic health records",
    "epa section 608": "epa 608",
    "read blueprints": "blueprint reading",
    "reading blueprints": "blueprint reading",
}

# Skills that are also ordinary English words or names ("go the extra mile", "excel at").
# These count only inside a skills section or list line ("Tools: Git, Excel"), or mid-sentence
# with their proper capitalization ("reports in Excel").
AMBIGUOUS_SKILLS = {
    "bash": "Bash",
    "bootstrap": "Bootstrap",
    "confluence": "Confluence",
    "excel": "Excel",
    "express": "Express",
    "go": "Go",
    "jenkins": "Jenkins",
    "oracle": "Oracle",
    "r": "R",
    "react": "React",
    "ruby": "Ruby",
    "rust": "Rust",
    "shell": "Shell",
    "slack": "Slack",
    "spark": "Spark",
    "spring": "Spring",
    "swift": "Swift",
}

# Field of study: up to four capitalized words on the same line, ending at a separator, a year,
# "GPA", a school name, or before "with" or "and" ("Computer Science with Robotics Minor"
# gives "Computer Science").
# Case-sensitive on purpose so ordinary lowercase words are never read as a field.
# A capitalized word, possibly hyphenated ("Accounting", "X-Ray", "Pre-Med")
_FIELD_WORD = r"[A-Z](?:[a-z]+(?:-[A-Z][a-z]+)?|-[A-Z][a-z]+)"
_FIELD = (
    r"(" + _FIELD_WORD + r"(?:[ \t]+" + _FIELD_WORD + r"){0,3})"
    r"(?=[ \t]*(?:[,;(|/\n–—]|-[ \t]|$)|[ \t]+(?:(?:with|and|GPA)\b|\d{4}\b)"
    # or right before the school's name ("Culinary Arts Johnson & Wales University")
    r"|(?:[ \t]+[A-Z&][\w&.'-]*){1,4}?[ \t]+(?:University|College|Institute|School|Academy)\b)"
)

# What follows "Bachelor of" / "Master of" / "Associate of" in a spelled-out degree name
_DEGREE_SUBJECT = (
    r"(?:science|arts?|fine[ \t]+arts?|business[ \t]+administration|education|engineering"
    r"|applied[ \t]+science|social[ \t]+work|music|nursing|public[ \t]+(?:administration|health)"
    r"|technology|laws?)"
)

# Spelled-out degrees, e.g. "Bachelor of Science", "Masters of Education", "Bachelor's Degree"
FULL_DEGREE_PATTERNS = [
    r"\b((?i:(?:bachelor|master|associate)(?:'?s)?[ \t]+(?:of|in)[ \t]+" + _DEGREE_SUBJECT + r"))",
    r"\b((?i:(?:bachelor|master|associate)(?:'?s)?[ \t]+degree))",
    r"\b((?i:ph\.?d\.?|doctorate|juris[ \t]+doctor|doctor[ \t]+of[ \t]+[a-z]+))",
]

# Between a degree and its field: "in", a colon, or a comma ("BS : Accounting",
# "Master of Science Degree, Information Technology"); an optional "Degree" comes first.
_FULL_DEGREE_SEPARATOR = r"(?:[ \t]+(?i:degree))?(?:[ \t]*[:,][ \t]*(?:in[ \t]+)?|[ \t]+in[ \t]+)"

# Abbreviated degrees, e.g. "B.S. Computer Science", "BBA", "M.Ed.". Uppercase only, and not
# directly after ", " so state codes such as "Starkville, MS" are not read as degrees.
ABBREV_DEGREE_PATTERN = (
    r"(?<!, )\b(B\.?S\.?N?|B\.?A\.?|BBA|BFA|M\.?S\.?N?|M\.?A\.?|MBA|MFA|M\.?Ed\.?"
    r"|A\.?A\.?S\.?|A\.?S\.?|A\.?A\.?|Ph\.?D\.?)"
)
_ABBREV_DEGREE_SEPARATOR = r"(?:[ \t]*[:,][ \t]*|[ \t]+)(?:in[ \t]+)?"

# Degrees that are meaningful even without a field of study
STANDALONE_DEGREE_PATTERNS = FULL_DEGREE_PATTERNS + [
    r"\b(MBA|BBA|BSN|MSN|MFA|BFA|AAS|Ph\.?D\.?)\b",
    # "BS : ..." even when the field cannot be read; state codes are never followed by ":"
    r"(?<!, )\b(B\.?S\.?|B\.?A\.?|M\.?S\.?|M\.?A\.?)(?=[ \t]*:)",
    r"\b((?i:high[ \t]+school[ \t]+diploma)|GED)\b",
    r"\b(H\.S\.?)(?=[ \t]|$)",
]

# Words that follow "MS"/"BS" without being a field of study (e.g. "MS Excel")
NON_FIELD_WORDS = {
    "access", "azure", "degree", "dynamics", "excel", "exchange", "office", "outlook",
    "powerpoint", "project", "sql", "teams", "visio", "windows", "word",
}
# A "field" containing one of these is the school's name ("BS, Jackson State University")
INSTITUTION_WORDS = {"university", "college", "institute", "school", "academy"}

DEGREE_NAMES = {
    "bachelorofscience": "Bachelor of Science",
    "bs": "Bachelor of Science",
    "bachelorofarts": "Bachelor of Arts",
    "bachelorofart": "Bachelor of Arts",
    "ba": "Bachelor of Arts",
    "bachelorofbusinessadministration": "Bachelor of Business Administration",
    "bba": "Bachelor of Business Administration",
    "bacheloroffinearts": "Bachelor of Fine Arts",
    "bacheloroffineart": "Bachelor of Fine Arts",
    "bfa": "Bachelor of Fine Arts",
    "bachelorofeducation": "Bachelor of Education",
    "bsn": "Bachelor of Science in Nursing",
    "bachelor": "Bachelor's Degree",
    "masterofscience": "Master of Science",
    "ms": "Master of Science",
    "masterofarts": "Master of Arts",
    "masterofart": "Master of Arts",
    "ma": "Master of Arts",
    "masterofbusinessadministration": "MBA",
    "mba": "MBA",
    "masteroffinearts": "Master of Fine Arts",
    "masteroffineart": "Master of Fine Arts",
    "mfa": "Master of Fine Arts",
    "masterofeducation": "Master of Education",
    "med": "Master of Education",
    "msn": "Master of Science in Nursing",
    "master": "Master's Degree",
    "associateofscience": "Associate of Science",
    "as": "Associate of Science",
    "associateofarts": "Associate of Arts",
    "aa": "Associate of Arts",
    "associateofappliedscience": "Associate of Applied Science",
    "aas": "Associate of Applied Science",
    "associate": "Associate Degree",
    "phd": "PhD",
    "doctorate": "PhD",
    "jurisdoctor": "Juris Doctor",
    "highschooldiploma": "High School Diploma",
    "highschool": "High School Diploma",
    # Abbreviations common on international resumes
    "be": "Bachelor of Engineering",
    "bachelorofengineering": "Bachelor of Engineering",
    "btech": "Bachelor of Technology",
    "bacheloroftechnology": "Bachelor of Technology",
    "bcom": "Bachelor of Commerce",
    "bachelorofcommerce": "Bachelor of Commerce",
    "bbm": "Bachelor of Business Management",
    "bca": "Bachelor of Computer Applications",
    "bsc": "Bachelor of Science",
    "bsba": "Bachelor of Science in Business Administration",
    "me": "Master of Engineering",
    "masterofengineering": "Master of Engineering",
    "mtech": "Master of Technology",
    "masteroftechnology": "Master of Technology",
    "mcom": "Master of Commerce",
    "mca": "Master of Computer Applications",
    "msc": "Master of Science",
    "mph": "Master of Public Health",
    "masterofpublichealth": "Master of Public Health",
    "edd": "Doctor of Education",
    "md": "Doctor of Medicine",
    "jd": "Juris Doctor",
    "hs": "High School Diploma",
    "ged": "GED",
}

# Section headers
SECTION_HEADERS = {
    "education": [
        r"education",
        r"education\s+(?:and|&)\s+training",
        r"academic background",
        r"academic credentials",
    ],
    "experience": [
        r"experience",
        r"work history",
        r"employment",
        r"professional experience",
        r"work experience",
    ],
    "skills": [
        r"skills",
        r"technical skills",
        r"competencies",
        r"technologies",
    ],
    "certifications": [
        r"certifications?",
        r"licenses?",
        r"credentials",
    ],
}

# Headings that are not extracted but still end the section before them
OTHER_SECTION_HEADERS = [
    r"(?:professional\s+|career\s+)?summary",
    r"(?:career\s+)?objective",
    r"(?:professional\s+)?profile",
    r"(?:academic\s+|personal\s+|selected\s+|key\s+)?projects?",
    r"references?",
    r"awards?(?:\s+(?:and|&)\s+honors)?",
    r"honors(?:\s+(?:and|&)\s+awards)?",
    r"publications?",
    r"volunteer(?:\s+experience|\s+work|ing)?",
    r"(?:extracurricular\s+)?activities",
    r"interests",
    r"leadership(?:\s+experience)?",
    r"highlights",
    r"accomplishments",
    r"additional\s+information",
    r"(?:summary\s+of\s+|core\s+)?qualifications",
    r"(?:professional\s+)?affiliations",
    r"languages",
]


def extract_email(text: str) -> Optional[str]:
    """Extract email address from text."""
    email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    match = re.search(email_pattern, text)
    return match.group(0) if match else None


def extract_phone(text: str) -> Optional[str]:
    """Extract phone number from text."""
    phone_pattern = r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'
    match = re.search(phone_pattern, text)
    return match.group(0) if match else None


def extract_location(text: str) -> Optional[str]:
    """Extract location (city, state) from text."""
    # Look for common patterns like "City, State" or "City, ST"
    location_pattern = r'([A-Z][a-z]+(?:\s[A-Z][a-z]+)*),\s*([A-Z]{2}|[A-Z][a-z]+)'

    # Search in first few lines (header area)
    lines = text.split('\n')[:10]
    for line in lines:
        # Header lines are short; the cap keeps one huge line from taking minutes
        match = re.search(location_pattern, line[:200])
        if match:
            return f"{match.group(1)}, {match.group(2)}"

    return None


@lru_cache(maxsize=None)
def _header_re(pattern: str) -> "re.Pattern":
    """A section header line, allowing decorators like "===" or "---" around it."""
    return re.compile(f'^[=\\-]*\\s*{pattern}\\s*[=:\\-]*$')


def find_section(text: str, section_name: str) -> Optional[str]:
    """
    Find and extract a section from resume text.

    Returns the text content of the section, or None if not found.
    """
    patterns = SECTION_HEADERS.get(section_name, [])
    if not patterns:
        return None

    lines = text.split('\n')

    # Find section start
    section_start = None
    for i, line in enumerate(lines):
        line_stripped = line.strip()
        if not line_stripped:
            continue

        line_lower = line_stripped.lower()

        # Check if this line is a section header
        for pattern in patterns:
            # Match at start of line, allowing for decorators like "===", "---", etc.
            if _header_re(pattern).search(line_lower):
                section_start = i
                break

        if section_start is not None:
            break

    if section_start is None:
        return None

    # Find section end (next major section or end of document)
    section_end = len(lines)
    all_section_patterns = [p for patterns in SECTION_HEADERS.values() for p in patterns]
    all_section_patterns += OTHER_SECTION_HEADERS

    for i in range(section_start + 1, len(lines)):
        line_stripped = lines[i].strip()
        if not line_stripped:
            continue

        line_lower = line_stripped.lower()

        # Check if this is another section header
        for pattern in all_section_patterns:
            if _header_re(pattern).search(line_lower):
                section_end = i
                break

        if section_end != len(lines):
            break

    return '\n'.join(lines[section_start:section_end])


def extract_skills(text: str) -> List[str]:
    """
    Extract skills from resume text using keyword matching.

    This is a baseline approach. Can be enhanced with NLP or LLM.
    """
    found_skills = set()
    folded = _fold(text)
    list_text = None

    for skill, pattern, name in _skill_patterns():
        # A cheap substring check skips the regex for the many skills that are not there
        if skill not in folded:
            continue
        if pattern is None:
            if list_text is None:
                list_text = _skill_list_text(text)
            if _has_ambiguous_skill(skill, text, list_text):
                found_skills.add(name)
        elif pattern.search(text):
            found_skills.add(name)

    return sorted(found_skills)


def _fold(text: str) -> str:
    """
    Lowercased text in which every case-insensitive match of an ASCII skill is a substring.

    casefold() turns the Turkish dotted capital I into "i" plus a combining dot, and leaves
    the dotless "ı" alone, while the regex treats both as "i".
    """
    return text.casefold().replace("̇", "").replace("ı", "i")


@lru_cache(maxsize=1)
def _skill_patterns() -> List[Tuple[str, Optional["re.Pattern"], str]]:
    """(skill, compiled pattern or None for ambiguous skills, display name), built once."""
    patterns = []
    for skill in sorted(COMMON_SKILLS):
        if skill in AMBIGUOUS_SKILLS:
            patterns.append((skill, None, AMBIGUOUS_SKILLS[skill]))
        elif not skill[-1].isalnum():
            # \b does not work after "+" or "#", so only anchor the start
            patterns.append((skill, re.compile(r"\b" + re.escape(skill), re.IGNORECASE),
                             _normalize_skill_name(skill)))
        else:
            patterns.append((skill, re.compile(r"\b" + re.escape(skill) + r"\b", re.IGNORECASE),
                             _normalize_skill_name(SKILL_CANONICAL.get(skill, skill))))
    return patterns


def _is_list_line(line: str) -> bool:
    """True for lines like "Tools: Git, Excel" or "- Python, Go, SQL"."""
    content = re.sub(r"^\s*[-*•]?\s*", "", line)
    content = re.sub(r"^[A-Za-z &/]{1,30}:\s*", "", content)
    items = [item.strip() for item in content.split(",")]
    return len(items) >= 2 and all(item and len(item.split()) <= 3 for item in items)


def _skill_list_text(text: str) -> str:
    """Collect the skills section and any list-style lines from the resume."""
    parts = []
    skills_section = find_section(text, "skills")
    if skills_section:
        parts.append(skills_section)
    parts.extend(line for line in text.split("\n") if _is_list_line(line))
    return "\n".join(parts)


def _has_ambiguous_skill(skill: str, text: str, list_text: str) -> bool:
    """Match an ambiguous skill only where it is clearly used as a skill name."""
    canonical = AMBIGUOUS_SKILLS[skill]

    if skill == "r":
        # Single-letter language: always case-sensitive, never "R&D" or a middle initial.
        # In prose it must follow a connector ("using R", "Python or R.").
        in_list = re.search(r"\bR\b(?![&'\-])", list_text)
        in_prose = re.search(
            r"(?:\b(?:in|with|using|and|or|of|like|including),?|,)[ \t]+R\b(?![&'\-]|\.\w)",
            text,
        )
        return bool(in_list or in_prose)

    if re.search(r"\b" + re.escape(skill) + r"\b", list_text, re.IGNORECASE):
        return True

    # Mid-sentence with proper capitalization: "built with React", "(Spring/Hibernate)"
    prose_pattern = r"(?:(?<=[a-z,] )|(?<=[/(]))" + re.escape(canonical) + r"\b"
    return re.search(prose_pattern, text) is not None


def _normalize_skill_name(skill: str) -> str:
    """Normalize skill name for display."""
    # Special cases with specific capitalization
    special_cases = {
        "javascript": "JavaScript",
        "typescript": "TypeScript",
        "python": "Python",
        "java": "Java",
        "sql": "SQL",
        "html": "HTML",
        "css": "CSS",
        "aws": "AWS",
        "gcp": "GCP",
        "mysql": "MySQL",
        "postgresql": "PostgreSQL",
        "mongodb": "MongoDB",
        "redis": "Redis",
        "node.js": "Node.js",
        "react": "React",
        "angular": "Angular",
        "vue": "Vue",
        "django": "Django",
        "flask": "Flask",
        "fastapi": "FastAPI",
        "docker": "Docker",
        "kubernetes": "Kubernetes",
        "git": "Git",
        "github": "GitHub",
        "gitlab": "GitLab",
        "tableau": "Tableau",
        "excel": "Excel",
        "pytorch": "PyTorch",
        "tensorflow": "TensorFlow",
        "numpy": "NumPy",
        "pandas": "Pandas",
        "scikit-learn": "scikit-learn",
        "vs code": "VS Code",
        "jupyter": "Jupyter",
        "power bi": "Power BI",
        "sqlite": "SQLite",
        "c++": "C++",
        "c#": "C#",
        "bls": "BLS",
        "acls": "ACLS",
        "cpr": "CPR",
        "cdl": "CDL",
        "hvac": "HVAC",
        "smaw": "SMAW",
        "fcaw": "FCAW",
        "gmaw": "GMAW",
        "mig welding": "MIG welding",
        "tig welding": "TIG welding",
        "epa 608": "EPA 608",
        "osha 10": "OSHA 10",
        "osha 30": "OSHA 30",
        "ase": "ASE",
        "national electrical code": "National Electrical Code",
        "microsoft office": "Microsoft Office",
        "microsoft word": "Microsoft Word",
        "microsoft outlook": "Microsoft Outlook",
        "quickbooks": "QuickBooks",
        "servsafe": "ServSafe",
        "active directory": "Active Directory",
        "security+": "Security+",
        "comptia a+": "CompTIA A+",
        "microsoft excel": "Microsoft Excel",
        "microsoft powerpoint": "Microsoft PowerPoint",
        "microsoft access": "Microsoft Access",
        "seo": "SEO",
        "crm": "CRM",
        "salesforce": "Salesforce",
        "gaap": "GAAP",
        "sap": "SAP",
        "peachtree": "Peachtree",
        "hris": "HRIS",
        "icd-10": "ICD-10",
        "hipaa": "HIPAA",
        "iv therapy": "IV therapy",
        "lockout/tagout": "Lockout/tagout",
        "iso 9001": "ISO 9001",
        "autocad": "AutoCAD",
        "solidworks": "SolidWorks",
        "cnc": "CNC",
        "adobe photoshop": "Adobe Photoshop",
        "photoshop": "Photoshop",
        "adobe illustrator": "Adobe Illustrator",
        "indesign": "InDesign",
        "adobe creative suite": "Adobe Creative Suite",
        "westlaw": "Westlaw",
        "lexisnexis": "LexisNexis",
    }

    skill_lower = skill.lower()
    if skill_lower in special_cases:
        return special_cases[skill_lower]

    # Default: capitalize first letter
    return skill.capitalize()


def extract_education(text: str) -> List[Education]:
    """
    Extract education information from resume text.

    Returns list of Education objects. Degree type comes from the degree itself
    (never from the field of study); field is None when not stated.
    """
    education_section = find_section(text, "education")
    whole_text = not education_section
    if whole_text:
        # Try to find degree mentions anywhere in text
        education_section = text

    education_list: List[Education] = []
    spans: List[Tuple[int, int, Education]] = []
    seen = set()

    def add(degree_raw: str, field: Optional[str], match: re.Match) -> None:
        degree = _normalize_degree(degree_raw)
        if field and field.split()[0].lower() in NON_FIELD_WORDS:
            return
        if field:
            field = _field_without_school(field)
        key = (degree, field.lower() if field else None)
        if key not in seen and (field or not any(e.degree == degree for e in education_list)):
            seen.add(key)
            entry = Education(degree=degree, field=field)
            education_list.append(entry)
            spans.append((match.start(), match.end(), entry))

    # Degrees with a field, e.g. "Bachelor of Science in Computer Science", "B.S. Computer Science",
    # "BS : Accounting"
    fielded_patterns = [p + _FULL_DEGREE_SEPARATOR + _FIELD for p in FULL_DEGREE_PATTERNS]
    fielded_patterns.append(ABBREV_DEGREE_PATTERN + _ABBREV_DEGREE_SEPARATOR + _FIELD)
    for pattern in fielded_patterns:
        for match in re.finditer(pattern, education_section):
            add(match.group(1), match.group(2), match)

    # Degrees named without a field, e.g. "MBA from Example University"
    for pattern in STANDALONE_DEGREE_PATTERNS:
        for match in re.finditer(pattern, education_section):
            degree = _normalize_degree(match.group(1))
            if not any(edu.degree == degree for edu in education_list):
                add(match.group(1), None, match)

    _read_degree_dates(education_section, spans, whole_text)
    return education_list


# "In progress", "2024 - Present": still studying (a year next to it is the start year)
_STUDYING_RE = re.compile(
    r"\b(?:in progress|candidate|pursuing|currently enrolled|present|current)\b", re.IGNORECASE)
# "Expected May 2028", "Anticipated graduation: 2027": the year next to it is the end year
_EXPECTED_RE = re.compile(r"\b(?:expected|anticipated)\b", re.IGNORECASE)
_IN_PROGRESS_ONLY_RE = re.compile(r"\bin progress\b", re.IGNORECASE)
_DEGREE_YEAR_RE = re.compile(r"\b(19[5-9]\d|20\d\d)\b")
# How far after a degree name its dates are looked for (the next degree name ends it sooner)
_DEGREE_DATE_CHARS = 160


def _read_degree_dates(section: str, spans: List[Tuple[int, int, Education]],
                       whole_text: bool = False) -> None:
    """
    Set each degree's year and whether it is still in progress, from the text on its line
    and just after it: "Expected May 2028", "In progress", or a year still to come. Without
    an education section (whole_text) a job's "2021 - Present" may sit next to a degree, so
    only "expected" and "in progress" count there.
    """
    starts = sorted(start for start, _, _ in spans)
    this_year = date.today().year
    for start, end, entry in spans:
        line_start = section.rfind("\n", 0, start) + 1
        later = [s for s in starts if s > start]
        stop = min([end + _DEGREE_DATE_CHARS] + later)
        # The dates usually come after the degree, on its line or the next ones
        after = section[end:stop]
        cut = re.search(r"(?i)\b(?:relevant )?(?:coursework|courses|honors|activities|thesis)\b",
                        after)
        if cut:
            after = after[:cut.start()]
        nearby = section[line_start:start] + " " + after
        years = [int(y) for y in _DEGREE_YEAR_RE.findall(nearby)]
        year = max(years) if years else None
        studying = bool((_IN_PROGRESS_ONLY_RE if whole_text else _STUDYING_RE).search(nearby))
        expected = bool(_EXPECTED_RE.search(nearby))
        # "Expected June 2016" on an old resume is a finished degree by now
        entry.in_progress = (studying or (expected and not (year and year < this_year))
                             or bool(year and year > this_year))
        # In "2025 - Present" the year is when the studies started, not a graduation year
        entry.year = None if studying and not expected and year and year <= this_year else year


def _field_without_school(field: str) -> Optional[str]:
    """Drop a school name the field ran into: "Business Finance Strayer University" gives
    "Business Finance" (the school word and the name word before it are removed)."""
    words = field.split()
    for k, word in enumerate(words):
        if word.lower() in INSTITUTION_WORDS:
            cut = k - 1
            if cut > 0 and words[cut].lower() == "state":  # "Jackson State University"
                cut -= 1
            return " ".join(words[:max(cut, 0)]) or None
    return field


def _normalize_degree(degree_raw: str) -> str:
    """Normalize a degree name or abbreviation to a canonical label."""
    key = re.sub(r"'s\b", "", degree_raw.lower())
    key = re.sub(r"[.\s]", "", key)
    # "Masters of ..." and "Associate in ..." name the same degrees as "Master of ..." / "of"
    key = re.sub(r"^(bachelor|master|associate)s", r"\1", key)
    key = re.sub(r"^(bachelor|master|associate)in", r"\1of", key)
    # "A.S. Degree" and "Bachelor's Degree" name the same degrees as "A.S." and "Bachelor's"
    if key.endswith("degree") and len(key) > len("degree"):
        key = key[: -len("degree")]
    return DEGREE_NAMES.get(key, re.sub(r"'S\b", "'s", " ".join(degree_raw.split()).title()))


# Characters that start a bullet point (PDF exports often use filled circles or squares)
BULLET_CHARS = (
    "-", "*", "\u2022", "\u25cf", "\u25cb", "\u25e6", "\u25aa", "\u25a0",
    "\u2023", "\u2043", "\u00b7", "\u2013", "\u27a2", "\u25ba", "\u2713",
)
_BULLET_PREFIX_RE = re.compile("^[" + re.escape("".join(BULLET_CHARS)) + r"]\s*")


# Job title keywords used to spot title lines in the experience section
TITLE_KEYWORDS = [
    "engineer", "developer", "analyst", "scientist", "manager", "director",
    "intern", "internship", "co-op", "specialist", "consultant", "coordinator",
    "administrator", "architect", "designer", "lead", "senior", "junior", "associate",
    "assistant", "researcher", "technician", "fellow", "tutor", "instructor", "teacher",
    "officer", "representative", "supervisor", "programmer", "trainee", "apprentice",
    "advisor", "accountant", "clerk",
    # Non-office roles
    # (words with common tech meanings, such as "server", "worker", "operator", or
    # "handler", only count inside a fuller title)
    "nurse", "driver", "cashier", "welder", "electrician", "mechanic", "cook", "chef",
    "laborer", "assembler", "aide", "caregiver", "therapist", "pharmacist", "bookkeeper",
    "receptionist", "secretary", "bartender", "housekeeper", "custodian", "janitor",
    "plumber", "carpenter", "machinist", "dispatcher", "paralegal", "counselor", "attendant",
    "courier", "stocker", "social worker", "warehouse worker", "factory worker",
    "machine operator", "equipment operator", "forklift operator", "material handler",
    "package handler", "food server", "restaurant server",
    "inspector", "foreman", "superintendent", "estimator", "hostess", "lifeguard", "trainer",
    "coach", "editor", "producer", "writer", "photographer", "lecturer", "professor",
    "recruiter", "buyer", "planner", "auditor", "teller", "banker", "underwriter", "agent",
    "attorney", "lawyer", "pilot", "paramedic", "phlebotomist", "dietitian", "stylist",
    "cosmetologist", "baker", "dishwasher", "president", "vice president", "owner", "founder",
    "childcare provider", "home health aide", "flight attendant",
]
# Whole words only (plural allowed), so "International" or "Engineering Co" are not titles
_TITLE_RE = re.compile(r"\b(?:" + "|".join(TITLE_KEYWORDS) + r")s?\b", re.IGNORECASE)

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# One end of a date range: "June 2021", "06/2021", or "2021"
# Month names and abbreviations only, so "Partners, 2019" is not read as a date
_MONTH_NAME = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_DATE_POINT = (
    r"(?:(?P<{p}mon>" + _MONTH_NAME + r")\.?[ \t,'\u2019]+|(?P<{p}num>\d{{1,2}})/)?"
    r"(?P<{p}year>(?:19|20)\d{{2}})"
)
DATE_RANGE_RE = re.compile(
    _DATE_POINT.format(p="s")
    + r"[ \t]*(?:-|–|—|to|until|through|till)[ \t]*"
    + r"(?:(?P<present>present|current|now|continuing|ongoing|(?:to[ \t]+|till[ \t]+)?date)\b|"
    + _DATE_POINT.format(p="e")
    + r")",
    re.IGNORECASE,
)


def _month(match: re.Match, prefix: str) -> Optional[int]:
    """Return the month number for one end of a date range, if stated."""
    name = match.group(f"{prefix}mon")
    if name:
        return MONTHS.get(name[:3].lower())
    num = match.group(f"{prefix}num")
    if num and 1 <= int(num) <= 12:
        return int(num)
    return None


def _years_from_date_range(line: str, today: date) -> Optional[float]:
    """
    Compute a job's duration in years from a date range such as "June 2021 - Present".

    Uses month precision when both ends name a month, otherwise whole years.
    Returns None when no range is found or the range is invalid.
    """
    match = DATE_RANGE_RE.search(line)
    if not match:
        return None

    start_year, start_month = int(match.group("syear")), _month(match, "s")
    if match.group("present"):
        end_year, end_month = today.year, today.month
    else:
        end_year, end_month = int(match.group("eyear")), _month(match, "e")

    if start_month and end_month:
        months = (end_year - start_year) * 12 + (end_month - start_month)
        years = round(months / 12, 1)
    else:
        years = float(end_year - start_year)

    return years if years >= 0 else None


def _is_date_line(line: str) -> bool:
    """True when a line holds only a date range, e.g. "May 2020 - May 2021"."""
    match = DATE_RANGE_RE.search(line)
    return bool(match) and not re.search(r"[A-Za-z]", line[: match.start()])


def _company_from_line(line: str) -> Optional[str]:
    """Take the company name from a line like "ABC Corporation, Jackson, MS"."""
    match = DATE_RANGE_RE.search(line)
    if match:
        line = line[: match.start()]
    company = re.split(r"\s*(?:[,|]|\s[-–—]\s)\s*", line.strip())[0].strip()
    return company or None


# A line holding only a location: "Starkville, MS", "Jackson, Mississippi", "Remote"
_LOCATION_LINE_RE = re.compile(
    r"^(?:[A-Z][A-Za-z.'\-]*(?:\s[A-Z][A-Za-z.'\-]*)*,\s*(?:[A-Z]{2}|[A-Z][a-z]+(?:\s[A-Z][a-z]+)*)"
    r"|remote|hybrid|on-?site)$",
    re.IGNORECASE,
)


def _company_above(lines: List[str], title_index: int, floor: int) -> Optional[str]:
    """
    Find a company written above the title (Company / Location / Title / Dates layout).

    Looks at the nearest non-location line between the previous job (floor) and the
    title. Returns None if that line looks like a bullet, sentence, or another title.
    """
    for k in range(title_index - 1, floor, -1):
        line = lines[k].strip()
        if not line or _LOCATION_LINE_RE.match(line) or _is_date_line(line):
            continue
        if (line.startswith(BULLET_CHARS)
                or not line[0].isupper()
                or line.endswith((".", ";", ","))
                or len(line) > 80
                or _looks_like_title(line)):
            return None
        return _company_from_line(line)
    return None


def _looks_like_title(line: str) -> bool:
    """True for short, capitalized, non-bullet lines containing a title keyword."""
    if len(line) >= 100 or line[0].islower() or line.startswith(BULLET_CHARS):
        return False
    return _TITLE_RE.search(line) is not None


def extract_experience(text: str, today: Optional[date] = None) -> List[Experience]:
    """
    Extract work experience from resume text.

    Each entry starts at a job-title line. The following lines (before any bullet
    points) supply the company and a date range used to compute years. If no company
    follows the title, a company line just above it is used instead. Fields that
    are not stated stay None.

    Args:
        text: Resume text
        today: Reference date for ranges ending in "Present" (defaults to today)
    """
    experience_section = find_section(text, "experience")
    if not experience_section:
        return []

    today = today or date.today()
    experience_list = []
    lines = experience_section.split('\n')

    i = 0
    prev_end = 0  # last line used by the previous job (0 is the section heading)
    while i < len(lines):
        line_stripped = lines[i].strip()

        # Skip empty lines, section headers, and anything that is not a title
        if (not line_stripped
                or line_stripped.lower().startswith(('experience', 'work'))
                or not _looks_like_title(line_stripped)):
            i += 1
            continue

        company = None
        years = _years_from_date_range(line_stripped, today)
        last_used = i

        # Read the header lines under the title, stopping at bullets or the next title
        for j in range(i + 1, min(i + 4, len(lines))):
            context_line = lines[j].strip()
            if not context_line:
                continue
            if context_line.startswith(BULLET_CHARS):
                break
            # A title-like line is the next job, unless it carries a location or dates
            # ("Lead Generation Partners, 2019-2021" is a company line)
            has_details = "," in context_line or DATE_RANGE_RE.search(context_line)
            if _looks_like_title(context_line) and not has_details:
                break

            if years is None:
                years = _years_from_date_range(context_line, today)
            if years is None:
                stated = re.search(r'(\d+)\+?\s*(?:years?|yrs?)', context_line, re.IGNORECASE)
                if stated:
                    years = float(stated.group(1))
            if company is None and not _is_date_line(context_line):
                company = _company_from_line(context_line)
            last_used = j

        if company is None:
            company = _company_above(lines, i, prev_end)
        if years is None:
            years = _years_above(lines, i, prev_end, today)

        experience_list.append(
            Experience(title=_title_without_dates(line_stripped), company=company, years=years)
        )
        prev_end = last_used
        i = last_used + 1

    return experience_list[:MAX_JOBS]


# Enough for long careers; more is usually a misread section
MAX_JOBS = 15


def _years_above(lines: List[str], title_index: int, floor: int, today: date) -> Optional[float]:
    """Years from a date-only line just above the title ("02/2016 to Current" then title)."""
    for k in range(title_index - 1, floor, -1):
        line = lines[k].strip()
        if line:
            return _years_from_date_range(line, today) if _is_date_line(line) else None
    return None


def _title_without_dates(line: str) -> str:
    """
    The title from a line that also holds dates, e.g. "Bale Inspector 01/2011 to 01/2012
    Company Name City, State" gives "Bale Inspector". Lines without dates are kept as is.
    """
    match = DATE_RANGE_RE.search(line)
    if not match:
        return line
    before = line[: match.start()].strip(" \t,-|–—")
    after = line[match.end():].strip(" \t,-|–—")
    for part in (before, after):
        if part and _looks_like_title(part):
            return part
    return line


def extract_certifications(text: str) -> List[str]:
    """
    Extract certifications from resume text: every line of a certifications or licenses
    section, plus named credentials anywhere else ("Certified Food Safety Manager",
    "Pharmacist License", "CPR").
    """
    cert_section = find_section(text, "certifications")

    certifications = []
    lines = cert_section.split('\n') if cert_section else []

    for line in lines:
        line_stripped = line.strip()
        # Skip section headers
        if not line_stripped or line_stripped.lower().startswith(('certification', 'license')):
            continue

        # Lines that look like certifications: short acronyms such as "BLS" count, but
        # bare years or other number-only lines do not
        line_cleaned = _BULLET_PREFIX_RE.sub('', line_stripped).strip()
        if (
            2 <= len(line_cleaned) < 100
            and not line_cleaned.endswith(':')
            and re.search(r"[A-Za-z]{2}", line_cleaned)
        ):
            certifications.append(line_cleaned)

    # Named credentials outside that section; skipped when already covered by a section line
    for pattern in (_CERTIFIED_RE, _CREDENTIAL_SUFFIX_RE, _CREDENTIAL_NAMES_RE):
        for match in pattern.finditer(text):
            name = " ".join(match.group(1).split())
            if not any(name.lower() in c.lower() for c in certifications):
                certifications.append(name)

    return certifications


# "Certified Food Safety Manager": "Certified" and up to five capitalized words
_CERTIFIED_RE = re.compile(r"\b(Certified(?:[ \t]+[A-Z][\w+/&-]*){1,5})")
# "Google AdWords Certification", "Electrician License": capitalized words, then the noun
_CREDENTIAL_SUFFIX_RE = re.compile(
    r"\b((?:[A-Z][\w+/&-]*[ \t]+){1,4}(?:Certification|Certificate|License|Licence))\b"
)
# Common credentials named by acronym or a fixed phrase (case-sensitive)
_CREDENTIAL_NAMES_RE = re.compile(
    r"\b(CPR|AED|BLS|ACLS|PALS|CNA|CPA|PMP|CHST|LPN|ServSafe|First Aid|Notary Public"
    r"|OSHA[ \t]+(?:10|30))\b"
)


PARSER_TYPES = ("rule_based", "bedrock_llm")


def get_parser(parser_type: Optional[str] = None) -> ResumeParser:
    """
    Get the resume parser for a type name.

    Args:
        parser_type: "rule_based" or "bedrock_llm". If None, uses the RESUME_PARSER_TYPE
                     environment variable, then the setting (from .env), then "rule_based".

    Returns:
        A shared ResumeParser instance for that type (so the Bedrock client is reused)

    Raises:
        ValueError: If parser_type is invalid
    """
    if parser_type is None:
        parser_type = os.getenv("RESUME_PARSER_TYPE") or settings.resume_parser_type
    parser_type = parser_type.lower()
    if parser_type not in PARSER_TYPES:
        raise ValueError(
            f"Invalid parser type: {parser_type}. "
            f"Supported types: 'rule_based', 'bedrock_llm'"
        )
    return _shared_parser(parser_type)


@lru_cache(maxsize=None)
def _shared_parser(parser_type: str) -> ResumeParser:
    if parser_type == "bedrock_llm":
        from jobconnect.resumes.bedrock_parser import BedrockLLMParser
        return BedrockLLMParser()
    from jobconnect.resumes.rule_based_parser import RuleBasedParser
    return RuleBasedParser()


def parse_resume(text: str, parser_type: Optional[str] = None) -> CandidateProfile:
    """
    Parse resume text into structured CandidateProfile.

    This function maintains backward compatibility while supporting
    multiple parser implementations.

    Args:
        text: Resume text (from extract_text module)
        parser_type: Optional parser type ("rule_based" or "bedrock_llm").
                    Defaults to RESUME_PARSER_TYPE env var or "rule_based"

    Returns:
        CandidateProfile with extracted fields

    Examples:
        # Default (rule-based)
        profile = parse_resume(text)

        # Explicit rule-based
        profile = parse_resume(text, parser_type="rule_based")

        # LLM on Bedrock (falls back to rule-based on errors)
        profile = parse_resume(text, parser_type="bedrock_llm")
    """
    parser = get_parser(parser_type)
    return parser.parse(text)
