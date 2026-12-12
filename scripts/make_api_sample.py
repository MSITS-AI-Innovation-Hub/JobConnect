#!/usr/bin/env python3
"""
Write docs/sample_recommendation_response.json by sending a fictional resume through the
real API (configured embedder, local job database, O*NET catalog if downloaded).

Usage:
    python scripts/make_api_sample.py
    python scripts/make_api_sample.py data/fixtures/sample_resume_truck_driver.txt
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient  # noqa: E402

from jobconnect.api.app import app  # noqa: E402


def main() -> int:
    resume = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        ROOT / "data" / "fixtures" / "sample_resume_nurse.txt")
    with TestClient(app) as client:  # runs startup, like the real server
        response = client.post(
            "/recommendations",
            files={"file": (resume.name, resume.read_bytes())},
            data={"max_results": "5"},
        )
    if response.status_code != 200:
        print(f"Request failed ({response.status_code}): {response.text}")
        return 1
    out = ROOT / "docs" / "sample_recommendation_response.json"
    out.write_text(json.dumps(response.json(), indent=2) + "\n")
    body = response.json()
    print(f"Wrote {out.relative_to(ROOT)}: {len(body['matches'])} matches, "
          f"model {body['embedding_model']}, warnings {body['warnings']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
