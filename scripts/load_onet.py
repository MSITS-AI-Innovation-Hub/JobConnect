#!/usr/bin/env python3
"""
Download the pinned O*NET release files used for occupation matching.

This is a one-time (or per-release) step. Files go to data/onet/<version>/ with a
manifest.json recording source URLs, sizes, SHA-256 hashes, and the license. Matching
resumes afterwards only reads these local files.

Usage:
    python scripts/load_onet.py           # download if missing
    python scripts/load_onet.py --force   # re-download
"""

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.occupations.onet_loader import (  # noqa: E402
    MANIFEST_FILE,
    ONET_FILES,
    ONET_VERSION,
    default_catalog_dir,
    load_catalog,
)

BASE_URL = "https://www.onetcenter.org"
VERSION_SLUG = ONET_VERSION.replace(".", "_")
SOURCE_URLS = {
    name: f"{BASE_URL}/dl_files/database/db_{VERSION_SLUG}_csv/{filename}"
    for name, filename in ONET_FILES.items()
    if name != "soc_crosswalk"
}
SOURCE_URLS["soc_crosswalk"] = f"{BASE_URL}/taxonomy/2019/soc/2019_to_SOC_Crosswalk.csv?fmt=csv"

LICENSE = {
    "name": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
    "url": "https://creativecommons.org/licenses/by/4.0/",
    "attribution": (
        f"This product includes information from the O*NET {ONET_VERSION} Database by the "
        "U.S. Department of Labor, Employment and Training Administration (USDOL/ETA). "
        "Used under the CC BY 4.0 license. O*NET is a trademark of USDOL/ETA."
    ),
}


def download(url: str, destination: Path) -> dict:
    partial = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
        while chunk := response.read(1 << 16):
            out.write(chunk)
    partial.replace(destination)
    data = destination.read_bytes()
    return {"url": url, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--force", action="store_true", help="re-download existing files")
    args = parser.parse_args()

    target = default_catalog_dir()
    target.mkdir(parents=True, exist_ok=True)
    manifest_path = target / MANIFEST_FILE
    manifest = {}
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files", {})

    for name, filename in ONET_FILES.items():
        path = target / filename
        if path.is_file() and filename in files and not args.force:
            print(f"  exists   {filename}")
            continue
        print(f"  download {filename} ...", flush=True)
        files[filename] = download(SOURCE_URLS[name], path)
        print(f"           {files[filename]['bytes']:,} bytes")

    manifest = {
        "version": ONET_VERSION,
        "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        "license": LICENSE,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    catalog = load_catalog(target)
    print(
        f"\nO*NET {catalog.version}: {len(catalog)} occupations, "
        f"{sum(len(t) for t in catalog.titles.values()):,} alternate titles, "
        f"{len(catalog.software)} occupations with software skills"
    )
    print(f"Saved to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
