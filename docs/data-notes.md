# Data Notes

**This repository does not include real agency data or real resumes.** Any included
datasets are synthetic samples or small excerpts of public reference data, listed below.

## Included

| Path | What it is | Type |
|------|------------|------|
| `data/fixtures/sample_jobs.json` | 36 made-up job postings at made-up employers | Synthetic |
| `data/fixtures/sample_resume*.txt`, `frontend/samples/*.txt` | Fictional resumes | Synthetic |
| `docs/sample_recommendation_response.json`, `docs/images/digest_preview.png` | API response and email preview built from the synthetic data | Synthetic |
| `data/fixtures/onet_excerpt/` | A few hundred rows of the O*NET 31.0 database, for tests | Public, U.S. Department of Labor, CC BY 4.0 |
| `data/reference/ms_places.csv` | Mississippi place names, ZIP codes, and map points for the distance filter (from the U.S. Census Gazetteer files, rebuilt by `scripts/build_places.py`) | Public, U.S. Census Bureau, public domain |

## Not included

| Data | Why | How to get it |
|------|-----|---------------|
| MDES job postings | Real agency data; collected only for this PoC with MDES approval | `scripts/collect_mdes.py` (see below and [MDES_JOBS.md](MDES_JOBS.md)) |
| Full O*NET database | Large public download | `python scripts/load_onet.py` |
| Embedding model | Large public download | `python scripts/download_model.py` |
| Resume benchmark set | Third-party dataset; not ours to redistribute | Public LiveCareer resume dataset on Hugging Face (`Divyaamith/Kaggle-Resume`), see [BEDROCK_INTEGRATION.md](BEDROCK_INTEGRATION.md) |
| Ranking grades (`labels.json`) | Contain real posting identifiers | Re-grade with `scripts/eval_ranking.py` |
| Any user resumes, accounts, or logs | Personal data | Never stored in the repository |

## MDES job postings

- Source: the public WINGS job search (wings.mdes.ms.gov) of the Mississippi Department of
  Employment Security.
- Access: MDES approved pulling postings for this PoC on 2026-11-17. That approval covers
  this project only. The site's robots.txt disallows crawlers, so **anyone reusing the
  collector must get their own written permission from MDES first.**
- Collection is deliberately gentle: one request at a time, a pause between requests, a
  request budget per run, and stop on errors.
- Schema of a collected posting (one JSON object per line, see
  `src/jobconnect/jobs/sources/mdes_wings.py`): `source_job_id`, `title`, `company`,
  `location`, `description`, `requirements`, `apply_url` (the WINGS posting page),
  `posted_at`, `expires_at`, `soc_code`, `employment_type`, `remote_type`, `collected_at`.
  `data/fixtures/sample_jobs.json` uses the same job fields with made-up values.
- Postings older than 45 days are dropped. A posting filled early stays listed until then.

## Resumes

- Without sign-in, an uploaded resume is processed in memory and not stored.
- With sign-in (optional), the file is stored in a private S3 bucket and the parsed
  profile in the database; deleting the resume or the account deletes both.
- Email and phone are removed from resume text before it is sent to Bedrock. Scanned
  resumes are sent as page pictures, so contact details on the page are visible to the
  model; the website says so.
- MDES approved sending resume text to Amazon Bedrock and storing resumes for signed-in
  users (November 2026).

## Data quality notes

- Many MDES postings state no degree or years in their requirements field; these are read
  from the description, which can misread alternate paths ("high school and 10 years, or
  associate and 8").
- Occupation codes on postings come from the feed and are uneven; some postings have none.
- The collector's 14 letter searches can miss titles whose words all start with other
  letters (for example "Welder"); not measured.
