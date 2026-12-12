"""
The frontend resume builder (frontend/js/resume-model.js) sends degree names that the
matcher must recognize; this reads them from the JavaScript so the two cannot drift apart.
"""

import re
from pathlib import Path

from jobconnect.api.schemas import CandidateProfile, Education
from jobconnect.matching.requirements import resume_degree_level

MODEL = Path(__file__).parent.parent / "frontend" / "js" / "resume-model.js"
EXPECTED = {"high_school": 0, "associate": 1, "bachelor": 2, "master": 3, "doctorate": 4}


def _degree_names():
    block = re.search(r"const DEGREE_NAMES = \{(.*?)\};", MODEL.read_text(), re.S).group(1)
    return dict(re.findall(r'(\w+): "([^"]+)"', block))


def test_builder_degree_names_are_recognized():
    names = _degree_names()
    assert set(names) == set(EXPECTED)
    for key, level in EXPECTED.items():
        profile = CandidateProfile(education=[Education(degree=names[key])])
        assert resume_degree_level(profile) == level, names[key]


def test_some_college_counts_as_high_school():
    profile = CandidateProfile(education=[Education(degree="Some college"),
                                          Education(degree=_degree_names()["high_school"])])
    assert resume_degree_level(profile) == 0
