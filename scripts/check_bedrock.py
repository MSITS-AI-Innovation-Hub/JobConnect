#!/usr/bin/env python3
"""
Check that this machine can call the Bedrock embedding model.

Makes one AWS identity call and three small embedding calls (a fraction of a cent).
Prints no keys.

Usage:
    python scripts/check_bedrock.py
    python scripts/check_bedrock.py --region us-east-1
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from jobconnect.config import settings  # noqa: E402
from jobconnect.matching.bedrock_embedder import (  # noqa: E402
    BEARER_ENV,
    BedrockEmbedder,
    BedrockNotConfiguredError,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Bedrock embedding access")
    parser.add_argument("--region", help="default: BEDROCK_REGION or AWS_REGION")
    args = parser.parse_args()

    try:
        import boto3
    except ImportError:
        print('boto3 is not installed. Run: pip install -e ".[aws]"')
        return 1

    region = args.region or settings.bedrock_region or settings.aws_region
    if not region:
        print("No region set. Add BEDROCK_REGION=us-east-1 to .env or pass --region.")
        return 1

    if settings.aws_bearer_token_bedrock or os.environ.get(BEARER_ENV):
        # A Bedrock API key cannot call other AWS services, so skip the identity check.
        print(f"1. Using a Bedrock API key (region {region})")
    else:
        try:
            identity = boto3.client("sts", region_name=region).get_caller_identity()
        except Exception as e:
            print(f"AWS credentials not working: {type(e).__name__}: {e}")
            print(f"   Simplest fix: put a Bedrock API key in .env as {BEARER_ENV}=...")
            return 1
        print(f"1. Credentials OK (account ending {identity['Account'][-4:]}, region {region})")

    embedder = BedrockEmbedder(region=region)
    try:
        (nurse,) = embedder.embed_query(
            ["Registered nurse, patient care, medication administration"]
        )
        rn_job, welder = embedder.embed(
            ["Hiring an RN for a hospital medical-surgical unit",
             "Welder for steel ship modules, MIG and TIG welding"]
        )
    except BedrockNotConfiguredError as e:
        print(f"2. Bedrock call failed: {e.__cause__ or e}")
        print("   Check that your IAM user or role allows bedrock:InvokeModel and that "
              f"'{embedder.model_id}' is enabled in the Bedrock console for {region}.")
        return 1
    print(f"2. Embedding call OK ({embedder.model_id}, {nurse.shape[0]} numbers per text)")
    print(f"3. Similarity nurse resume vs RN job: {float(nurse @ rn_job):.3f}  "
          f"vs welder job: {float(nurse @ welder):.3f}  (first should be higher)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
