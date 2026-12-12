#!/usr/bin/env python3
"""
Download the sentence embedding model once (about 90 MB from Hugging Face).

After this, the ranker loads the model from the local cache only and never downloads
during a request.

Usage:
    python scripts/download_model.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402


def main() -> int:
    from sentence_transformers import SentenceTransformer

    print(f"Downloading {settings.embedding_model} ...", flush=True)
    model = SentenceTransformer(settings.embedding_model)
    vector = model.encode(["test sentence"], normalize_embeddings=True)[0]
    print(f"Ready: {settings.embedding_model} ({len(vector)} dimensions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
