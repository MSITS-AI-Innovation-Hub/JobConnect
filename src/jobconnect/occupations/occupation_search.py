"""
Rank O*NET occupations for a parsed resume profile.

Matching is lexical and deterministic so every candidate can be explained:

- Titles (primary signal): resume job titles are compared with O*NET occupation titles,
  alternate job titles, and reported titles using IDF-weighted token overlap.
- Software skills (secondary signal): resume skills are matched to O*NET "Software Skills"
  workplace examples by whole name or a documented alias, weighted by IDF so tools used
  almost everywhere (e.g. Microsoft Excel) count for very little.

Several occupations are returned on purpose; a title like "Data Analyst" is listed under
more than one O*NET occupation.
"""

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from jobconnect.api.schemas import CandidateProfile
from jobconnect.occupations.models import (
    OccupationCandidate,
    OccupationMatchResult,
    SocTarget,
    TitleEvidence,
)
from jobconnect.occupations.onet_loader import OnetCatalog, get_catalog
from jobconnect.occupations.soc_mapper import map_to_00

# Skills get at most this share of the score; titles get the rest. The share shrinks when
# a resume lists few recognizable software skills (common for non-technical jobs).
SKILL_WEIGHT = 0.35
MIN_SCORE = 0.15
# Most recent job counts most; later entries are older roles
RECENCY_WEIGHTS = (1.0, 0.85, 0.7, 0.6, 0.5)
AMBIGUITY_MARGIN = 0.05
# Share of a title match that comes from the occupation's own title; breaks ties when an
# alternate title such as "Truck Driver" is listed under several occupations
OFFICIAL_TITLE_SHARE = 0.15
# Minimum skill weight (sum of IDF) used as the denominator, so one very common skill
# such as Excel cannot produce full skill coverage on its own
MIN_SKILL_WEIGHT = 4.0

# Seniority and role-stage words that do not change which occupation a title belongs to
TITLE_NOISE = {
    "senior", "sr", "junior", "jr", "entry", "level",
    "intern", "internship", "co", "op", "coop", "trainee", "apprentice", "undergraduate",
    "i", "ii", "iii", "iv",
}
# Seniority words that are also job nouns ("School Principal", "Team Lead"): ignored only
# when they are not the last word of the title
LEADING_NOISE = {"lead", "principal"}
STOPWORDS = {"a", "an", "and", "of", "the", "for", "in", "to", "or", "with", "at"}

# Resume skill (lowercase) -> O*NET workplace example names it stands for.
# Only needed where O*NET uses a longer or vendor-prefixed name.
SKILL_ALIASES: Dict[str, Tuple[str, ...]] = {
    "sql": ("Structured query language SQL", "Structure query language SQL"),
    "excel": ("Microsoft Excel",),
    "word": ("Microsoft Word",),
    "powerpoint": ("Microsoft PowerPoint",),
    "outlook": ("Microsoft Outlook",),
    "power bi": ("Microsoft Power BI",),
    "sharepoint": ("Microsoft SharePoint",),
    "aws": ("Amazon Web Services AWS software",),
    "azure": ("Microsoft Azure software",),
    "google cloud": ("Google Cloud software",),
    "gcp": ("Google Cloud software",),
    "java": ("Oracle Java",),
    "html": ("Hypertext markup language HTML",),
    "css": ("Cascading style sheets CSS",),
    "jupyter": ("Jupyter Notebook",),
    "jira": ("Atlassian JIRA",),
    "confluence": ("Atlassian Confluence",),
    "salesforce": ("Salesforce software",),
    "spark": ("Apache Spark",),
    "hadoop": ("Apache Hadoop",),
    "hive": ("Apache Hive",),
    "kafka": ("Apache Kafka",),
    "airflow": ("Apache Airflow",),
    "matlab": ("The MathWorks MATLAB",),
    "spss": ("IBM SPSS Statistics",),
    "stata": ("StataCorp Stata",),
    "looker": ("Google Looker Analytics",),
    "angular": ("Google Angular",),
    "vue": ("Vue.js",),
    "vue.js": ("Vue.js",),
    "spring": ("Spring Framework", "Spring Boot"),
    "jenkins": ("Jenkins CI",),
    "rust": ("Rust programming language",),
    "photoshop": ("Adobe Photoshop",),
    "autocad": ("Autodesk AutoCAD",),
    "quickbooks": ("Intuit QuickBooks",),
    "ansible": ("Ansible software",),
    "shell": ("Shell script", "UNIX Shell"),
    "unix": ("UNIX",),
    "visual basic": ("Microsoft Visual Basic",),
    "vba": ("Microsoft Visual Basic for Applications VBA",),
}

_TOKEN_RE = re.compile(r"[a-z0-9+#]+")


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "is", "us")):
        return token[:-1]
    return token


def title_tokens(title: str) -> FrozenSet[str]:
    """Normalize a job title to a set of meaningful, singularized tokens."""
    words = _TOKEN_RE.findall(title.lower().replace("&", " and "))
    last = len(words) - 1
    return frozenset(
        _stem(w)
        for i, w in enumerate(words)
        if w not in STOPWORDS
        and w not in TITLE_NOISE
        and not (w in LEADING_NOISE and i < last)
    )


@dataclass(frozen=True)
class _TitleEntry:
    code: str
    text: str
    tokens: FrozenSet[str]
    weight: float
    is_official: bool


class OccupationMatcher:
    """Index over one OnetCatalog; build once, reuse for every profile."""

    def __init__(self, catalog: OnetCatalog):
        self.catalog = catalog
        self._build_title_index()
        self._build_skill_index()

    def _build_title_index(self) -> None:
        raw: List[Tuple[str, str, FrozenSet[str], bool]] = []
        for code, occupation in self.catalog.occupations.items():
            alternates = self.catalog.titles.get(code, set()) - {occupation.title}
            for name, is_official in [(occupation.title, True)] + [(a, False) for a in alternates]:
                tokens = title_tokens(name)
                if tokens:
                    raw.append((code, name, tokens, is_official))

        doc_freq: Dict[str, int] = defaultdict(int)
        for _, _, tokens, _ in raw:
            for token in tokens:
                doc_freq[token] += 1
        total = len(raw) or 1
        self._title_idf = {t: math.log(1 + total / df) for t, df in doc_freq.items()}
        self._unknown_idf = max(self._title_idf.values(), default=1.0)

        self._titles: List[_TitleEntry] = []
        self._title_postings: Dict[str, List[int]] = defaultdict(list)
        for code, name, tokens, is_official in raw:
            weight = sum(self._title_idf[t] for t in tokens)
            idx = len(self._titles)
            self._titles.append(_TitleEntry(code, name, tokens, weight, is_official))
            for token in tokens:
                self._title_postings[token].append(idx)

    def _build_skill_index(self) -> None:
        self._skill_codes: Dict[str, Set[str]] = defaultdict(set)
        for code, examples in self.catalog.software.items():
            for example in examples:
                self._skill_codes[example.lower()].add(code)
        total = len(self.catalog.software) or 1
        self._skill_idf = {
            name: math.log(total / len(codes)) for name, codes in self._skill_codes.items()
        }

    # -- title matching -------------------------------------------------------

    def _title_scores(
        self, resume_titles: Sequence[str]
    ) -> Tuple[Dict[str, float], Dict[str, List[TitleEvidence]]]:
        scores: Dict[str, float] = {}
        evidence: Dict[str, Dict[str, TitleEvidence]] = defaultdict(dict)

        for position, resume_title in enumerate(resume_titles):
            recency = RECENCY_WEIGHTS[min(position, len(RECENCY_WEIGHTS) - 1)]
            query = title_tokens(resume_title)
            known = {t for t in query if t in self._title_idf}
            if not known:
                continue
            # Unknown tokens still count against the match so "Data Wizard" is not "Data"
            query_weight = sum(self._title_idf.get(t, self._unknown_idf) for t in query)

            candidates: Set[int] = set()
            for token in known:
                candidates.update(self._title_postings[token])

            best: Dict[str, Tuple[float, str]] = {}
            official: Dict[str, float] = {}
            for idx in candidates:
                entry = self._titles[idx]
                overlap = sum(self._title_idf[t] for t in query & entry.tokens)
                similarity = overlap / math.sqrt(query_weight * entry.weight)
                if entry.is_official:
                    official[entry.code] = similarity
                if similarity > best.get(entry.code, (0.0, ""))[0]:
                    best[entry.code] = (similarity, entry.text)

            for code, (similarity, text) in best.items():
                blended = (
                    (1 - OFFICIAL_TITLE_SHARE) * similarity
                    + OFFICIAL_TITLE_SHARE * official.get(code, 0.0)
                )
                weighted = blended * recency
                if weighted > scores.get(code, 0.0):
                    scores[code] = weighted
                previous = evidence[code].get(resume_title)
                if previous is None or similarity > previous.similarity:
                    evidence[code][resume_title] = TitleEvidence(
                        resume_title=resume_title,
                        onet_title=text,
                        similarity=round(similarity, 3),
                    )

        return scores, {code: list(ev.values()) for code, ev in evidence.items()}

    # -- skill matching -------------------------------------------------------

    def resolve_skill(self, skill: str) -> List[str]:
        """O*NET workplace example names (lowercase) that a resume skill refers to."""
        key = skill.strip().lower()
        names = [a.lower() for a in SKILL_ALIASES.get(key, ())] or [key]
        return [name for name in names if name in self._skill_codes]

    def _skill_scores(
        self, skills: Iterable[str]
    ) -> Tuple[Dict[str, float], Dict[str, List[str]], int, float]:
        resolved = {}
        for skill in dict.fromkeys(skills):  # keep order, drop duplicates
            names = self.resolve_skill(skill)
            if names:
                resolved[skill] = names

        total_weight = sum(max(self._skill_idf[n] for n in names) for names in resolved.values())
        matched_weight: Dict[str, float] = defaultdict(float)
        matched_skills: Dict[str, List[str]] = defaultdict(list)
        for skill, names in resolved.items():
            per_code: Dict[str, float] = {}
            for name in names:
                for code in self._skill_codes[name]:
                    per_code[code] = max(per_code.get(code, 0.0), self._skill_idf[name])
            for code, weight in per_code.items():
                matched_weight[code] += weight
                matched_skills[code].append(skill)

        if total_weight <= 0:
            return {}, {}, len(resolved), 0.0
        denominator = max(total_weight, MIN_SKILL_WEIGHT)
        scores = {code: weight / denominator for code, weight in matched_weight.items()}
        return scores, dict(matched_skills), len(resolved), total_weight

    # -- public API -----------------------------------------------------------

    def match(
        self,
        titles: Sequence[str],
        skills: Sequence[str],
        top_k: int = 5,
        supported_codes: Optional[Iterable[str]] = None,
    ) -> OccupationMatchResult:
        """Rank occupations for resume job titles (most recent first) and skills."""
        titles = [t.strip() for t in titles if t and t.strip()]
        supported = list(supported_codes) if supported_codes is not None else None
        warnings: List[str] = []

        title_scores, title_evidence = self._title_scores(titles)
        skill_scores, skill_evidence, recognized_skills, skill_weight = self._skill_scores(
            skills
        )

        if not titles and not skills:
            warnings.append("Profile has no job titles or skills; cannot suggest occupations.")
        elif titles and not title_scores:
            warnings.append("Resume job titles did not match any O*NET title.")
        if skills and recognized_skills == 0:
            warnings.append("None of the resume skills appear in the O*NET software list.")

        use_titles = bool(title_scores)
        skill_share = SKILL_WEIGHT * min(1.0, skill_weight / MIN_SKILL_WEIGHT)
        if not use_titles and skill_scores:
            warnings.append("Ranking by skills only; results are less reliable.")

        candidates: List[OccupationCandidate] = []
        for code in set(title_scores) | set(skill_scores):
            t_score = title_scores.get(code, 0.0)
            s_score = skill_scores.get(code, 0.0)
            if use_titles:
                score = (1 - skill_share) * t_score + skill_share * s_score
            else:
                score = s_score
            if score < MIN_SCORE:
                continue
            occupation = self.catalog.occupations[code]
            candidates.append(
                OccupationCandidate(
                    onet_code=code,
                    title=occupation.title,
                    score=round(score, 3),
                    confidence=_confidence(score) if use_titles else "low",
                    title_score=round(t_score, 3),
                    skill_score=round(s_score, 3),
                    matched_titles=sorted(
                        title_evidence.get(code, []), key=lambda e: -e.similarity
                    ),
                    matched_skills=skill_evidence.get(code, []),
                    mapping=map_to_00(code, self.catalog, supported),
                )
            )

        candidates.sort(key=lambda c: (-c.score, c.onet_code))
        candidates = candidates[:top_k]

        targets = _group_targets(candidates)
        ambiguous = (
            len(targets) > 1 and targets[0].score - targets[1].score < AMBIGUITY_MARGIN
        )
        if ambiguous:
            warnings.append(
                "Several occupations fit about equally well; review the candidates."
            )
        unmapped = [c.onet_code for c in candidates if c.mapping.status != "mapped"]
        if unmapped:
            warnings.append(f"No validated .00 code for: {', '.join(unmapped)}.")

        return OccupationMatchResult(
            candidates=candidates,
            targets=targets,
            ambiguous=ambiguous,
            warnings=warnings,
            catalog_version=self.catalog.version,
        )

    def match_profile(
        self,
        profile: CandidateProfile,
        top_k: int = 5,
        supported_codes: Optional[Iterable[str]] = None,
    ) -> OccupationMatchResult:
        """Rank occupations for a parsed resume profile."""
        titles = [e.title for e in profile.experience if e.title]
        return self.match(titles, profile.skills, top_k=top_k, supported_codes=supported_codes)


def _confidence(score: float) -> str:
    if score >= 0.7:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def _group_targets(candidates: List[OccupationCandidate]) -> List[SocTarget]:
    """Roll detailed candidates up to their `.00` codes, keeping which ones contributed."""
    targets: Dict[str, SocTarget] = {}
    for candidate in candidates:  # already sorted best first
        mapping = candidate.mapping
        if mapping.status != "mapped":
            continue
        target = targets.get(mapping.target_code)
        if target is None:
            targets[mapping.target_code] = SocTarget(
                target_code=mapping.target_code,
                target_title=mapping.target_title,
                soc_code=mapping.soc_code,
                score=candidate.score,
                source_codes=[candidate.onet_code],
                mdes_supported=mapping.mdes_supported,
            )
        else:
            target.source_codes.append(candidate.onet_code)
    return sorted(targets.values(), key=lambda t: (-t.score, t.target_code))


@lru_cache(maxsize=1)
def get_matcher() -> OccupationMatcher:
    """Matcher over the default downloaded catalog, built once per process."""
    return OccupationMatcher(get_catalog())


def match_profile(
    profile: CandidateProfile,
    top_k: int = 5,
    supported_codes: Optional[Iterable[str]] = None,
) -> OccupationMatchResult:
    """Convenience wrapper using the default catalog."""
    return get_matcher().match_profile(profile, top_k=top_k, supported_codes=supported_codes)
