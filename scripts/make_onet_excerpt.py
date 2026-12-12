#!/usr/bin/env python3
"""
Copy every row for a fixed set of occupations from the downloaded O*NET release into
data/fixtures/onet_excerpt/, so tests can run without the full (gitignored) catalog.

Usage:
    python scripts/load_onet.py
    python scripts/make_onet_excerpt.py
"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.occupations.onet_loader import (  # noqa: E402
    MANIFEST_FILE,
    ONET_FILES,
    ONET_VERSION,
    default_catalog_dir,
)

EXCERPT_CODES = {
    "13-2099.00", "13-2099.01",  # Financial Specialists, All Other / Quantitative Analysts
    "15-1243.00",  # Database Architects
    "15-1252.00", "15-1253.00", "15-1254.00",  # Software, QA, Web
    "15-2041.00",  # Statisticians
    "15-2051.00", "15-2051.01", "15-2051.02",  # Data Scientists and two detailed children
    "29-1141.00", "29-1141.01",  # Registered Nurses / Acute Care Nurses
    "43-5011.00", "43-5011.01",  # Cargo and Freight Agents / Freight Forwarders
    "53-3032.00", "53-3033.00",  # Heavy and Light Truck Drivers
}

CODE_COLUMNS = {"soc_crosswalk": "O*NET-SOC 2019 Code"}


def main() -> int:
    source = default_catalog_dir()
    target = settings.fixtures_dir / "onet_excerpt"
    target.mkdir(parents=True, exist_ok=True)

    for name, filename in ONET_FILES.items():
        column = CODE_COLUMNS.get(name, "O*NET-SOC Code")
        with (source / filename).open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = [row for row in reader if row[column] in EXCERPT_CODES]
            fields = reader.fieldnames
        with (target / filename).open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print(f"  {filename}: {len(rows)} rows")

    manifest = {
        "version": f"{ONET_VERSION}-excerpt",
        "description": "All rows for EXCERPT_CODES, copied from the O*NET release for tests.",
        "codes": sorted(EXCERPT_CODES),
    }
    (target / MANIFEST_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
