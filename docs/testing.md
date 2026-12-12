# Testing and Evaluation

All results below were measured during the PoC (November to December 2026). They describe
the prototype, not a production system.

## Automated tests

| Suite | Command | Result |
|-------|---------|--------|
| Python (unit and API) | `pytest --cov=jobconnect` | 1,084 passed, 4 skipped, 98% line coverage |
| Website | `node --test frontend/tests/` | 52 passed |

On a fresh clone, 3 more tests skip until `python scripts/load_onet.py` has downloaded the
full O*NET catalog, and 4 PostgreSQL tests skip unless `JOBCONNECT_TEST_POSTGRES_URL` points
at a test database.

Tests use fictional resumes and synthetic jobs only (`data/fixtures/`, `frontend/samples/`),
plus a small excerpt of public O*NET data. Bedrock, Google, and S3 calls are mocked.

## Resume reading accuracy

Scored against hand-written answer keys (job titles, employers, dates, years, degree level,
field, skills, certifications). Details and per-measure tables:
[BEDROCK_INTEGRATION.md](BEDROCK_INTEGRATION.md); script: `scripts/benchmark_parsers.py`.

| Test | AI reader (Claude Sonnet 4.5) | Rule-based reader |
|------|-------------------------------|-------------------|
| 80 resumes not used during development (public LiveCareer dataset, anonymized by the dataset) | about 93% | about 68% |
| Two-column layout detection (10 two-column, 130 one-column PDFs) | 10 of 10 found, 0 false alarms | |
| 9 fictional scanned resumes (faded, phone photo, sideways, upside down, two columns, blank) | 8 of 8 with text read at 99.4-99.8% of words, blank refused | refuses scans |
| The 50 benchmark resumes as damaged scans, against the same files as text PDFs | job titles 96.3% (98.1%), degree level 86% (96%), certifications 85.7% (83.7%) | refuses scans |

## Ranking quality

The top jobs for six fictional resumes (nurse, data analyst, student, software engineer,
retail, truck driver) were graded 0 to 3 on real postings, 312 grades in all. The grades
were drafted with AI help and **still need review by a person** (ideally MDES staff).
Graded postings are real data and are not included in this repository.

| Ranker version | Mean NDCG@10 (Amazon Nova embeddings) |
|----------------|----------------------------------------|
| heuristic-v2 | 0.675 |
| heuristic-v3 (current) | 0.769 |

The student resume stays weakest (about 0.45). Details: [RANKING_EVAL.md](RANKING_EVAL.md);
script: `scripts/eval_ranking.py`.

## Live checks on AWS

- Health, status, and recommendation requests on the deployed API after each release.
- About 3.5 seconds per upload with the AI reader (about 2.5 s reading, about 1 s ranking,
  measured with 2,962 jobs); 11-16 seconds for a scanned resume.
- Daily job refresh checked in its logs; about 8,000 open postings in early December 2026.
- The always-visible "no hiring guarantee" disclaimer and "Listings updated as of" date
  checked on the live site at phone and desktop widths.

## Not tested

- No load test: capacity (estimated at a few thousand uploads an hour with two tasks) is
  not measured.
- No usability study with job seekers or MDES staff.
- No person-reviewed relevance labels (see above).
- No accessibility audit beyond basic checks (labels, keyboard use, contrast by design).
