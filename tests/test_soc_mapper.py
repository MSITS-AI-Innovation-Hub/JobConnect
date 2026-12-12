"""
Tests for the O*NET catalog loader and `.00` code mapping.

Uses the committed O*NET excerpt (real reference data, see its README). The few cases the
real taxonomy does not contain, such as a SOC code with no `.00` occupation, use small
synthetic catalogs built in the test.
"""

import socket
from pathlib import Path

import pytest

from jobconnect.occupations.occupation_search import OccupationMatcher
from jobconnect.occupations.onet_loader import (
    CatalogNotFoundError,
    Occupation,
    OnetCatalog,
    load_catalog,
)
from jobconnect.occupations.soc_mapper import map_to_00

EXCERPT_DIR = Path(__file__).parent.parent / "data" / "fixtures" / "onet_excerpt"


@pytest.fixture(scope="module")
def catalog() -> OnetCatalog:
    return load_catalog(EXCERPT_DIR)


def _synthetic_catalog(*occupations: Occupation) -> OnetCatalog:
    return OnetCatalog(version="synthetic", occupations={o.code: o for o in occupations})


class TestLoader:
    def test_loads_excerpt(self, catalog):
        assert len(catalog) == 16
        assert catalog.version == "31.0-excerpt"
        assert catalog.get("15-1252.00").title == "Software Developers"

    def test_crosswalk_attached(self, catalog):
        occupation = catalog.get("15-2051.01")
        assert occupation.soc_code == "15-2051"
        assert occupation.soc_title == "Data Scientists"

    def test_titles_and_software_loaded(self, catalog):
        assert "Data Analyst" in catalog.titles["15-2051.00"]
        assert "Python" in catalog.software["15-2051.00"]

    def test_missing_catalog_explains_how_to_fix(self, tmp_path):
        with pytest.raises(CatalogNotFoundError, match="load_onet.py"):
            load_catalog(tmp_path)

    def test_loading_and_matching_need_no_network(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted")

        monkeypatch.setattr(socket, "create_connection", refuse)
        monkeypatch.setattr(socket.socket, "connect", refuse)
        matcher = OccupationMatcher(load_catalog(EXCERPT_DIR))
        result = matcher.match(["Data Analyst"], ["Python", "SQL"])

        assert result.candidates
        assert result.candidates[0].mapping.status == "mapped"


class TestMapTo00:
    def test_00_code_maps_to_itself(self, catalog):
        mapping = map_to_00("15-1252.00", catalog)

        assert mapping.status == "mapped"
        assert mapping.target_code == "15-1252.00"
        assert mapping.target_title == "Software Developers"
        assert "already" in mapping.reason

    def test_detailed_code_rolls_up_via_crosswalk(self, catalog):
        mapping = map_to_00("15-2051.01", catalog)

        assert mapping.status == "mapped"
        assert mapping.soc_code == "15-2051"
        assert mapping.target_code == "15-2051.00"
        assert "crosswalk" in mapping.reason

    def test_several_detailed_codes_share_one_target(self, catalog):
        targets = {map_to_00(c, catalog).target_code for c in ("15-2051.01", "15-2051.02")}
        assert targets == {"15-2051.00"}

    @pytest.mark.parametrize("code", ["", "15-2051", "152051.00", "abc", "15-2051.1"])
    def test_invalid_format(self, catalog, code):
        mapping = map_to_00(code, catalog)

        assert mapping.status == "invalid_code"
        assert mapping.target_code is None

    def test_code_not_in_taxonomy(self, catalog):
        mapping = map_to_00("99-9999.00", catalog)

        assert mapping.status == "unmapped"
        assert mapping.target_code is None

    def test_missing_00_is_not_manufactured(self):
        """A detailed code whose SOC has no .00 occupation must stay unmapped."""
        catalog = _synthetic_catalog(
            Occupation("98-1234.01", "Example Specialists", "", "98-1234", "Example Group")
        )
        mapping = map_to_00("98-1234.01", catalog)

        assert mapping.status == "unmapped"
        assert mapping.target_code is None
        assert "no .00" in mapping.reason

    def test_missing_crosswalk_is_unmapped(self):
        catalog = _synthetic_catalog(Occupation("98-1234.00", "Example Workers", ""))
        mapping = map_to_00("98-1234.00", catalog)

        assert mapping.status == "unmapped"
        assert "crosswalk" in mapping.reason

    def test_00_under_a_different_soc_is_rejected(self):
        """The .00 target must belong to the same SOC as the source code."""
        catalog = _synthetic_catalog(
            Occupation("98-1234.01", "Example Specialists", "", "98-1234", "Example Group"),
            Occupation("98-1234.00", "Mislabeled", "", "98-9999", "Other Group"),
        )
        assert map_to_00("98-1234.01", catalog).status == "unmapped"

    def test_mdes_support_unknown_by_default(self, catalog):
        assert map_to_00("15-1252.00", catalog).mdes_supported is None

    def test_mdes_support_checked_against_supplied_list(self, catalog):
        supported = {"15-2051.00"}

        assert map_to_00("15-2051.01", catalog, supported).mdes_supported is True
        assert map_to_00("15-1252.00", catalog, supported).mdes_supported is False

    def test_every_mapping_is_backed_by_the_taxonomy(self, catalog):
        for code in catalog.occupations:
            mapping = map_to_00(code, catalog)
            assert mapping.status == "mapped"
            target = catalog.get(mapping.target_code)
            assert target is not None
            assert target.soc_code == catalog.get(code).soc_code
