"""
Plain-language explanations built only from computed evidence.

Every sentence comes from a template filled with skills or requirement checks that were
actually found. Nothing is guessed, and a skill missing from the resume is described as
"not found in your resume", never as something the person lacks.
"""

from typing import List, Optional, Sequence

from jobconnect.api.schemas import RequirementCheck
from jobconnect.matching.requirements import MET, NOT_FOUND, SkillComparison

NOTICE = (
    "Recommendations are advisory. They are based only on what was found in the resume and "
    "the job posting, and are not a guarantee of hiring or eligibility. Please confirm "
    "details on the original posting."
)


def join_words(items: Sequence[str]) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _plural(items: Sequence[str], one: str, many: str) -> str:
    return one if len(items) == 1 else many


def explain(
    skills: SkillComparison,
    checks: Sequence[RequirementCheck],
    semantic: Optional[float],
    occupation_title: Optional[str] = None,
    level_note: Optional[str] = None,
    title_note: Optional[str] = None,
) -> str:
    """Build the explanation for one job."""
    sentences: List[str] = []

    if skills.matched_required:
        sentences.append(
            f"This job asks for {join_words(skills.matched_required)}, "
            + _plural(skills.matched_required, "which is", "all found")
            + " in your resume."
        )
    if skills.missing_required:
        sentences.append(
            f"{join_words(skills.missing_required)} "
            + _plural(skills.missing_required, "is required but was", "are required but were")
            + " not found in your resume."
        )
    if skills.matched_preferred:
        sentences.append(
            f"It also mentions {join_words(skills.matched_preferred)}, "
            + _plural(skills.matched_preferred, "which is", "which are")
            + " in your resume."
        )
    if skills.missing_preferred:
        sentences.append(
            f"{join_words(skills.missing_preferred)} "
            + _plural(skills.missing_preferred, "is preferred but was", "are preferred but were")
            + " not found in your resume."
        )

    sentences.extend(check.detail for check in checks)

    if title_note:
        sentences.append(title_note)

    if occupation_title:
        sentences.append(f"It fits one of your matched occupations, {occupation_title}.")

    if level_note:
        sentences.append(level_note)

    if semantic is not None and (semantic >= 0.6 or not sentences):
        strength = "closely" if semantic >= 0.6 else "somewhat" if semantic >= 0.3 else "loosely"
        sentences.append(f"The job description is {strength} related to your resume.")

    return " ".join(sentences)


def missing_requirements(skills: SkillComparison, checks: Sequence[RequirementCheck]) -> List[str]:
    """Short labels for every required item the resume did not clearly show."""
    labels = [f"{s} (skill not found in resume)" for s in skills.missing_required]
    for check in checks:
        if check.status == MET:
            continue
        reason = "not found in resume" if check.status == NOT_FOUND else "not met"
        labels.append(f"{check.name} ({reason})")
    return labels
