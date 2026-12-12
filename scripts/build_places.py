#!/usr/bin/env python3
"""
Build data/reference/ms_places.csv: the map points used by the distance filter.

Reads the U.S. Census Bureau 2024 Gazetteer files (public domain): Mississippi places
(cities, towns, villages, and census-designated places) and ZIP code areas (ZCTAs). Only
Mississippi rows are kept. The result is committed, so the API never downloads anything;
run this again only to move to a newer Gazetteer year.

Usage:
    python scripts/build_places.py                         # download the two files
    python scripts/build_places.py --place P.txt --zcta Z.txt   # use files already downloaded
"""

import argparse
import csv
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.jobs.places import PLACES_FILE, normalize_place  # noqa: E402

BASE_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer"
PLACE_URL = f"{BASE_URL}/2024_gaz_place_28.txt"  # 28 is Mississippi's state code
ZCTA_URL = f"{BASE_URL}/2024_Gaz_zcta_national.zip"
# Mississippi ZIP codes run from 386 to 397
MS_ZIP_PREFIXES = tuple(str(prefix) for prefix in range(386, 398))
PLACE_SUFFIXES = (" city", " town", " village", " CDP")


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "jobconnect-build-places"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _rows(text: str):
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    for row in reader:
        # The last column name and values carry trailing spaces in the Gazetteer files
        yield {key.strip(): (value or "").strip() for key, value in row.items()}


def place_rows(text: str):
    seen = set()
    for row in _rows(text):
        name = row["NAME"]
        for suffix in PLACE_SUFFIXES:
            if name.endswith(suffix):
                name = name[: -len(suffix)]
                break
        key = normalize_place(name)
        if key in seen:  # two places share a name (e.g. two Bogue Chitto CDPs): keep the first
            continue
        seen.add(key)
        yield "place", name, row["INTPTLAT"], row["INTPTLONG"]


def zip_rows(text: str):
    for row in _rows(text):
        if row["GEOID"].startswith(MS_ZIP_PREFIXES):
            yield "zip", row["GEOID"], row["INTPTLAT"], row["INTPTLONG"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--place", type=Path, help="Local copy of the Mississippi place file")
    parser.add_argument("--zcta", type=Path, help="Local copy of the national ZCTA .txt file")
    args = parser.parse_args()

    place_text = (args.place.read_text(encoding="utf-8") if args.place
                  else _download(PLACE_URL).decode("utf-8"))
    if args.zcta:
        zcta_text = args.zcta.read_text(encoding="utf-8")
    else:
        with zipfile.ZipFile(io.BytesIO(_download(ZCTA_URL))) as archive:
            name = next(n for n in archive.namelist() if n.endswith(".txt"))
            zcta_text = archive.read(name).decode("utf-8")

    rows = list(place_rows(place_text)) + list(zip_rows(zcta_text))
    PLACES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with PLACES_FILE.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(["kind", "name", "lat", "lon"])
        writer.writerows(rows)
    places = sum(1 for row in rows if row[0] == "place")
    print(f"Wrote {places} places and {len(rows) - places} ZIP codes to {PLACES_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
