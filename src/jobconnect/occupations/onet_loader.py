"""
Load the local O*NET occupation catalog.

The catalog is downloaded once with ``scripts/load_onet.py`` and then read from disk.
Nothing in this module touches the network, so matching a resume never calls O*NET.
"""

import csv
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Set

from jobconnect.config import settings

ONET_VERSION = "31.0"

# Logical name -> CSV file name inside the release directory
ONET_FILES = {
    "occupations": "occupation_data.csv",
    "job_titles": "job_titles.csv",
    "reported_titles": "sample_of_reported_titles.csv",
    "software_skills": "software_skills.csv",
    "soc_crosswalk": "soc_crosswalk.csv",
}

MANIFEST_FILE = "manifest.json"


class CatalogNotFoundError(FileNotFoundError):
    """Raised when the O*NET files have not been downloaded yet."""


@dataclass(frozen=True)
class Occupation:
    """One O*NET-SOC occupation and its official 2018 SOC parent."""

    code: str
    title: str
    description: str
    soc_code: Optional[str] = None
    soc_title: Optional[str] = None


@dataclass
class OnetCatalog:
    """In-memory view of the O*NET files needed for occupation matching."""

    version: str
    occupations: Dict[str, Occupation]
    # O*NET code -> alternate job titles (job_titles + sample_of_reported_titles)
    titles: Dict[str, Set[str]] = field(default_factory=dict)
    # O*NET code -> software workplace examples (e.g. "Python", "Microsoft Excel")
    software: Dict[str, Set[str]] = field(default_factory=dict)
    source_dir: Optional[Path] = None

    def get(self, code: str) -> Optional[Occupation]:
        return self.occupations.get(code)

    def __contains__(self, code: str) -> bool:
        return code in self.occupations

    def __len__(self) -> int:
        return len(self.occupations)


def default_catalog_dir() -> Path:
    """Directory where scripts/load_onet.py stores the pinned release."""
    return settings.onet_dir / ONET_VERSION


def _read_rows(path: Path) -> List[Dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_catalog(directory: Optional[Path] = None) -> OnetCatalog:
    """
    Read the O*NET CSV files from ``directory`` into an OnetCatalog.

    Raises CatalogNotFoundError if any required file is missing.
    """
    directory = Path(directory) if directory else default_catalog_dir()
    missing = [name for name in ONET_FILES.values() if not (directory / name).is_file()]
    if missing:
        raise CatalogNotFoundError(
            f"O*NET catalog not found in {directory} (missing: {', '.join(missing)}). "
            "Run: python scripts/load_onet.py"
        )

    version = ONET_VERSION
    manifest = directory / MANIFEST_FILE
    if manifest.is_file():
        version = json.loads(manifest.read_text(encoding="utf-8")).get("version", version)

    crosswalk = {
        row["O*NET-SOC 2019 Code"]: (row["2018 SOC Code"], row["2018 SOC Title"])
        for row in _read_rows(directory / ONET_FILES["soc_crosswalk"])
    }

    occupations: Dict[str, Occupation] = {}
    for row in _read_rows(directory / ONET_FILES["occupations"]):
        code = row["O*NET-SOC Code"]
        soc_code, soc_title = crosswalk.get(code, (None, None))
        occupations[code] = Occupation(
            code=code,
            title=row["Title"],
            description=row["Description"],
            soc_code=soc_code,
            soc_title=soc_title,
        )

    titles: Dict[str, Set[str]] = {}
    for name, column in (("job_titles", "Job Title"), ("reported_titles", "Reported Job Title")):
        for row in _read_rows(directory / ONET_FILES[name]):
            code = row["O*NET-SOC Code"]
            if code in occupations and row[column]:
                titles.setdefault(code, set()).add(row[column])

    software: Dict[str, Set[str]] = {}
    for row in _read_rows(directory / ONET_FILES["software_skills"]):
        code = row["O*NET-SOC Code"]
        if code in occupations and row["Workplace Example"]:
            software.setdefault(code, set()).add(row["Workplace Example"])

    return OnetCatalog(
        version=version,
        occupations=occupations,
        titles=titles,
        software=software,
        source_dir=directory,
    )


@lru_cache(maxsize=1)
def get_catalog() -> OnetCatalog:
    """Load the default catalog once per process and reuse it for every resume."""
    return load_catalog()
