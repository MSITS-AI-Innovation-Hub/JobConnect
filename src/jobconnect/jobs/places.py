"""
Map points for Mississippi cities and ZIP codes, for the "within N miles" job filter.

The points come from the U.S. Census Bureau 2024 Gazetteer (public domain), cut down to
Mississippi by scripts/build_places.py into data/reference/ms_places.csv. Distances are
straight-line miles between the points, not driving distance.
"""

import csv
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

from jobconnect.config import settings

PLACES_FILE: Path = settings.data_dir / "reference" / "ms_places.csv"

_ZIP_RE = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")
_STATE_RE = re.compile(r"[\s,]+(?:ms|miss|mississippi)\.?$", re.I)
_SAINT_RE = re.compile(r"^st\.?\s+", re.I)
EARTH_RADIUS_MILES = 3958.8


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float


def normalize_place(text: str) -> str:
    """Lookup key: "D'Iberville, MS" matches "d iberville", "St. Martin" "Saint Martin"."""
    text = _STATE_RE.sub("", (text or "").strip())
    text = text.split(",")[0]
    text = _SAINT_RE.sub("saint ", text.strip())
    text = re.sub(r"[.'’]", "", text.lower())
    return re.sub(r"[\s-]+", " ", text).strip()


def zip_code(text: str) -> Optional[str]:
    match = _ZIP_RE.match(text or "")
    return match.group(1) if match else None


def distance_miles(a: Place, b: Place) -> float:
    """Straight-line (great-circle) distance."""
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat, dlon = lat2 - lat1, math.radians(b.lon - a.lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


class PlaceIndex:
    def __init__(self, places: Dict[str, Place], zips: Dict[str, Place]):
        self._places = places
        self._zips = zips

    @classmethod
    def from_csv(cls, path: Path) -> "PlaceIndex":
        places: Dict[str, Place] = {}
        zips: Dict[str, Place] = {}
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                place = Place(row["name"], float(row["lat"]), float(row["lon"]))
                if row["kind"] == "zip":
                    zips[row["name"]] = place
                else:
                    places.setdefault(normalize_place(row["name"]), place)
        return cls(places, zips)

    def __len__(self) -> int:
        return len(self._places) + len(self._zips)

    def nearest(self, lat: float, lon: float, max_miles: float = 25) -> Optional[Place]:
        """The closest city or town to a map point, if one is within max_miles."""
        point = Place("", lat, lon)
        best, best_miles = None, max_miles
        for place in self._places.values():
            miles = distance_miles(point, place)
            if miles <= best_miles:
                best, best_miles = place, miles
        return best

    def find(self, text: Optional[str]) -> Optional[Place]:
        """A Mississippi city or town name (with or without ', MS') or a ZIP code."""
        if not text or not text.strip():
            return None
        code = zip_code(text)
        if code:
            return self._zips.get(code)
        return self._places.get(normalize_place(text))


@lru_cache(maxsize=1)
def default_places() -> Optional[PlaceIndex]:
    """The committed Mississippi table, or None if the file is missing."""
    if not PLACES_FILE.exists():
        return None
    return PlaceIndex.from_csv(PLACES_FILE)


# A ZIP code typed without a distance means "near this ZIP", not "jobs listing this ZIP"
DEFAULT_ZIP_RADIUS_MILES = 25

UNKNOWN_PLACE = ("We could not find \"{location}\" on the Mississippi map, so jobs were "
                 "matched by the place name instead of distance.")


@dataclass(frozen=True)
class Area:
    """Where to look for jobs: by distance when center is set, otherwise by place name."""

    location: Optional[str] = None
    center: Optional[Place] = None
    radius_miles: Optional[float] = None
    places: Optional[PlaceIndex] = None

    def miles_to(self, job_location: Optional[str]) -> Optional[float]:
        """Miles from the center to a job's location, or None if it is not on the map."""
        where = self.places.find(job_location) if self.places else None
        if where is None or self.center is None:
            return None
        return distance_miles(self.center, where)


def resolve_area(location: Optional[str], radius_miles: Optional[float], remote_only: bool,
                 warnings: List[str]) -> Area:
    """
    Turn the typed place and distance into an Area. With a radius and a Mississippi city or
    ZIP code, jobs are kept by distance; otherwise, or if the place is not on the map (a
    warning is added), by the place name in the job's location.
    """
    location = (location or "").strip() or None
    if location and radius_miles is None and zip_code(location):
        radius_miles = DEFAULT_ZIP_RADIUS_MILES
    if location and radius_miles and not remote_only:
        places = default_places()
        center = places.find(location) if places else None
        if center is not None:
            return Area(location, center, radius_miles, places)
        warnings.append(UNKNOWN_PLACE.format(location=location))
    return Area(location=location)
