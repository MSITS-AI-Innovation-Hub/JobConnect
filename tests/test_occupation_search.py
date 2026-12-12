"""
Tests for ranking O*NET occupations from a parsed resume profile.

Runs against the committed O*NET excerpt. One test uses the full downloaded catalog and is
skipped when it has not been downloaded (python scripts/load_onet.py).
"""

from pathlib import Path

import pytest

from jobconnect.api.schemas import CandidateProfile, Experience
from jobconnect.occupations.occupation_search import OccupationMatcher, title_tokens
from jobconnect.occupations.onet_loader import default_catalog_dir, load_catalog
from jobconnect.resumes.parse_profile import parse_resume

ROOT = Path(__file__).parent.parent
EXCERPT_DIR = ROOT / "data" / "fixtures" / "onet_excerpt"
FIXTURES_DIR = ROOT / "data" / "fixtures"


@pytest.fixture(scope="module")
def matcher() -> OccupationMatcher:
    return OccupationMatcher(load_catalog(EXCERPT_DIR))


def _profile(filename: str) -> CandidateProfile:
    return parse_resume((FIXTURES_DIR / filename).read_text())


def _codes(result):
    return [c.onet_code for c in result.candidates]


class TestTitleNormalization:
    def test_seniority_and_plurals_ignored(self):
        assert title_tokens("Senior Software Engineer II") == title_tokens("Software Engineers")

    def test_lead_and_principal_kept_as_nouns(self):
        assert title_tokens("Principal Software Engineer") == {"software", "engineer"}
        assert title_tokens("School Principal") == {"school", "principal"}
        assert title_tokens("Team Lead") == {"team", "lead"}

    def test_intern_ignored(self):
        assert title_tokens("Data Science Intern") == {"data", "science"}

    def test_ampersand_and_punctuation(self):
        assert title_tokens("R&D Analyst (Contract)") == {"r", "d", "analyst", "contract"}

    def test_plural_rules(self):
        assert title_tokens("Secretaries") == {"secretary"}
        assert title_tokens("Business Analysis") == {"business", "analysis"}


class TestFixtureResumes:
    def test_data_analyst_resume(self, matcher):
        result = matcher.match_profile(_profile("sample_resume.txt"))

        assert _codes(result)[0] == "15-2051.00"
        assert len(result.candidates) >= 3
        assert result.catalog_version == "31.0-excerpt"

    def test_software_engineer_resume(self, matcher):
        result = matcher.match_profile(_profile("sample_resume_software_engineer.txt"))

        top = result.candidates[0]
        assert top.onet_code == "15-1252.00"
        assert top.confidence == "high"
        assert {"Software Engineer", "Junior Software Developer"} == {
            e.resume_title for e in top.matched_titles
        }

    def test_company_first_resume(self, matcher):
        result = matcher.match_profile(_profile("sample_resume_company_first.txt"))

        assert _codes(result)[0] == "15-2051.00"

    def test_evidence_is_returned(self, matcher):
        top = matcher.match_profile(_profile("sample_resume.txt")).candidates[0]

        assert top.matched_titles[0].onet_title == "Data Analyst"
        assert {"Python", "SQL", "Tableau"} <= set(top.matched_skills)
        assert 0 < top.skill_score <= 1 and 0 < top.title_score <= 1


class TestRollUp:
    def test_detailed_occupations_roll_up_to_00(self, matcher):
        result = matcher.match_profile(_profile("sample_resume.txt"))
        target = next(t for t in result.targets if t.target_code == "15-2051.00")

        assert {"15-2051.00", "15-2051.01"} <= set(target.source_codes)
        assert target.target_title == "Data Scientists"

    def test_candidate_keeps_its_own_title(self, matcher):
        """A rolled-up candidate shows the detailed title, not the .00 title."""
        result = matcher.match(["Business Intelligence Analyst"], [])
        top = result.candidates[0]

        assert top.onet_code == "15-2051.01"
        assert top.title == "Business Intelligence Analysts"
        assert top.mapping.target_code == "15-2051.00"

    def test_nurse_specialty_rolls_up(self, matcher):
        result = matcher.match(["Registered Nurse"], [])

        assert _codes(result)[0] == "29-1141.00"
        assert result.targets[0].source_codes == ["29-1141.00", "29-1141.01"]


class TestAmbiguity:
    def test_shared_title_returns_several_occupations(self, matcher):
        result = matcher.match(["Data Analyst"], [])

        assert result.ambiguous
        assert len({t.target_code for t in result.targets}) >= 3
        assert any("equally" in w for w in result.warnings)

    def test_skills_break_title_ties(self, matcher):
        result = matcher.match(["Data Analyst"], ["Python", "Tableau", "R", "SQL"])

        assert _codes(result)[0] == "15-2051.00"

    def test_shared_alternate_title_prefers_official_match(self, matcher):
        """'Truck Driver' is also a Freight Forwarders title; truck driver jobs rank first."""
        codes = _codes(matcher.match(["Truck Driver"], []))

        assert set(codes[:2]) == {"53-3032.00", "53-3033.00"}
        assert codes.index("43-5011.01") > 1

    def test_clear_title_is_not_ambiguous(self, matcher):
        assert not matcher.match(["Registered Nurse"], []).ambiguous


class TestSkills:
    def test_alias_resolves_to_onet_name(self, matcher):
        assert "structured query language sql" in matcher.resolve_skill("SQL")
        assert matcher.resolve_skill("excel") == ["microsoft excel"]

    def test_no_substring_matching(self, matcher):
        assert matcher.resolve_skill("Java") == ["oracle java"]
        assert matcher.resolve_skill("Jav") == []

    def test_common_skill_alone_does_not_rank(self, matcher):
        """Excel is listed for every excerpt occupation, so it carries no signal."""
        result = matcher.match([], ["Excel"])

        assert result.candidates == []

    def test_skills_only_is_low_confidence(self, matcher):
        result = matcher.match([], ["Python", "Tableau", "SQL", "R"])

        assert result.candidates
        assert all(c.confidence == "low" for c in result.candidates)
        assert any("skills only" in w for w in result.warnings)

    def test_few_software_skills_do_not_penalize_title(self, matcher):
        """Non-technical resumes with no software skills still get a confident match."""
        top = matcher.match(["Registered Nurse"], ["Excel"]).candidates[0]

        assert top.onet_code == "29-1141.00"
        assert top.confidence == "high"


class TestEdgeCases:
    def test_empty_profile(self, matcher):
        result = matcher.match_profile(CandidateProfile())

        assert result.candidates == []
        assert result.targets == []
        assert any("no job titles or skills" in w for w in result.warnings)

    def test_unknown_title_warns(self, matcher):
        result = matcher.match(["Zookeeper"], [])

        assert result.candidates == []
        assert any("did not match" in w for w in result.warnings)

    def test_unknown_skills_warn(self, matcher):
        result = matcher.match([], ["Underwater Basket Weaving"])

        assert any("software list" in w for w in result.warnings)

    def test_blank_titles_ignored(self, matcher):
        profile = CandidateProfile(experience=[Experience(title=None), Experience(title="  ")])

        assert matcher.match_profile(profile).candidates == []

    def test_recent_title_outweighs_older(self, matcher):
        result = matcher.match(["Registered Nurse", "Software Developer"], [])
        codes = _codes(result)

        assert codes.index("29-1141.00") < codes.index("15-1252.00")

    def test_top_k(self, matcher):
        assert len(matcher.match(["Data Analyst"], [], top_k=2).candidates) == 2

    def test_supported_codes_flow_to_targets(self, matcher):
        result = matcher.match(["Data Analyst"], [], supported_codes={"15-2051.00"})
        flags = {t.target_code: t.mdes_supported for t in result.targets}

        assert flags["15-2051.00"] is True
        assert flags["15-2041.00"] is False

    def test_deterministic_and_serializable(self, matcher):
        profile = _profile("sample_resume.txt")
        first = matcher.match_profile(profile).model_dump_json()

        assert first == matcher.match_profile(profile).model_dump_json()


@pytest.mark.skipif(
    not (default_catalog_dir() / "occupation_data.csv").is_file(),
    reason="full O*NET catalog not downloaded (python scripts/load_onet.py)",
)
def test_full_catalog_fixture_resumes():
    """Against all 1,016 occupations, each fixture resume's expected occupation is first."""
    matcher = OccupationMatcher(load_catalog())
    expected = {
        "sample_resume.txt": "15-2051.00",
        "sample_resume_software_engineer.txt": "15-1252.00",
        "sample_resume_company_first.txt": "15-2051.00",
    }
    for filename, code in expected.items():
        result = matcher.match_profile(_profile(filename))
        assert result.candidates[0].onet_code == code, filename
        assert len(result.targets) >= 3
        for candidate in result.candidates:
            assert candidate.mapping.status == "mapped"
