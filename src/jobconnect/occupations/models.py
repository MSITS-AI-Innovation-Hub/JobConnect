"""
Pydantic models for occupation matching results.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

MappingStatus = Literal["mapped", "unmapped", "invalid_code"]
Confidence = Literal["high", "medium", "low"]


class SocMapping(BaseModel):
    """How one O*NET-SOC code was mapped to a validated `.00` target code."""

    source_code: str
    soc_code: Optional[str] = None
    target_code: Optional[str] = None
    target_title: Optional[str] = None
    status: MappingStatus
    reason: str
    # None means unknown: no MDES-supported code list has been provided yet
    mdes_supported: Optional[bool] = None


class TitleEvidence(BaseModel):
    """A resume job title and the O*NET title it matched."""

    resume_title: str
    onet_title: str
    similarity: float


class OccupationCandidate(BaseModel):
    """One detailed O*NET occupation that fits the profile, with its evidence."""

    onet_code: str
    title: str
    score: float
    confidence: Confidence
    title_score: float
    skill_score: float
    matched_titles: List[TitleEvidence] = Field(default_factory=list)
    matched_skills: List[str] = Field(default_factory=list)
    mapping: SocMapping


class SocTarget(BaseModel):
    """A validated `.00` code with the detailed occupations that rolled up to it."""

    target_code: str
    target_title: str
    soc_code: str
    score: float
    source_codes: List[str]
    mdes_supported: Optional[bool] = None


class OccupationMatchResult(BaseModel):
    """Ranked occupation candidates for one profile."""

    candidates: List[OccupationCandidate] = Field(default_factory=list)
    targets: List[SocTarget] = Field(default_factory=list)
    ambiguous: bool = False
    warnings: List[str] = Field(default_factory=list)
    catalog_version: str
