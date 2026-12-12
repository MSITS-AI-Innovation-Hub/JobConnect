# JobConnect

AI-assisted job matching for Mississippi job seekers: upload a resume, see the open
Mississippi Works jobs that fit, and why.

> **Disclaimer:** This repository contains code and supporting materials developed as part
> of a Mississippi Artificial Intelligence Innovation Hub Proof of Concept project. The
> contents are provided for prototype demonstration purposes. They are not production
> ready by default and may include simplified workflows, incomplete security guardrails,
> placeholder integrations, or reduced controls appropriate only for a Proof-of-Concept
> environment.

## Overview

This repository contains the code and documentation for an Artificial Intelligence
Innovation Hub Proof of Concept focused on helping job seekers find the jobs posted on
Mississippi Works that fit their experience. The PoC was developed to explore whether
AI resume reading and semantic matching could help the Mississippi Department of
Employment Security (MDES) and the people it serves by turning one resume into a ranked,
explained list of open Mississippi jobs. The project demonstrates feasibility within a
limited prototype environment and is not a production-ready solution.

## Agency Problem

Job seekers on Mississippi Works search one job title or keyword at a time and have to
guess which postings fit their background. People whose experience is described in
different words than a posting (a career changer, a recent graduate, someone moving from
the military or retail) easily miss jobs they qualify for, and staff time to help each
person is limited.

## PoC Scope and Demonstrated Capabilities

Demonstrated live on AWS (November to December 2026), using public MDES WINGS postings with
MDES approval:

- Resume upload in PDF, Word, or text, including scanned PDFs, read by an AI reader
  (Claude Sonnet 4.5 on Amazon Bedrock) with a rule-based fallback
- Mapping to official O*NET-SOC `.00` occupations
- Ranking of all open Mississippi jobs by meaning, skills, and requirements, with Strong /
  Good / Fair labels and a plain-language reason for each match (no percentages)
- Filters: city or ZIP code with distance, remote, education, years of experience, job type
- Editing what was read from the resume and re-ranking; a resume builder for people
  without a resume
- Browse and search all jobs without a resume, with "Listings updated as of" date
- Optional Google sign-in: saved resume, saved and tracked jobs, account deletion
- Daily automatic job refresh
- An always-visible notice that matches do not guarantee hiring

Built but not switched on: weekly job-match emails (needs Amazon SES).

## Architecture Overview

![JobConnect architecture](docs/images/architecture.png)

A static website (AWS Amplify) calls a FastAPI service (Docker on ECS Fargate). The API
reads the resume (Amazon Bedrock), maps occupations (local O*NET catalog), ranks jobs
stored in PostgreSQL (RDS) using Amazon Nova embeddings plus skill and requirement checks,
and returns explained matches. A scheduled Fargate task refreshes postings every night.
Details: [docs/architecture.md](docs/architecture.md).

## Repository Structure

```
.
├── README.md, LICENSE, CHANGELOG.md, .env.example, pyproject.toml, Dockerfile
├── frontend/            Website (HTML, CSS, JavaScript; no build step) and its tests
├── src/jobconnect/      Backend (Python package)
│   ├── api/             FastAPI routes and schemas
│   ├── resumes/         Text extraction, rule-based and AI resume readers, scan reader
│   ├── occupations/     O*NET catalog and occupation matching
│   ├── jobs/            Job sources (synthetic, MDES), storage, search, distance
│   ├── matching/        Embeddings, requirement checks, ranking, explanations
│   ├── accounts/        Sign-in, saved resumes and jobs, weekly email
│   └── observability/   Logging
├── deploy/              AWS IAM policy and task templates, network script (infrastructure)
├── scripts/             Command-line tools: load data, collect jobs, evaluate, deploy
├── data/
│   ├── fixtures/        Synthetic jobs and fictional resumes, O*NET test excerpt
│   └── reference/       Public Mississippi places file for the distance filter
├── tests/               Python tests
└── docs/                Documentation and images
```

The layout keeps the Python package under `src/jobconnect/` (standard Python packaging)
and the infrastructure templates in `deploy/`, rather than the Hub's `src/backend` and
`infra/` folder names.

## Setup

Requires Python 3.11+. Runs locally with synthetic data and no AWS account:

```bash
git clone https://github.com/MSITS-AI-Innovation-Hub/JobConnect.git
cd JobConnect
python3 -m venv venv && source venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python scripts/load_onet.py && python scripts/download_model.py && python scripts/sync_jobs.py
uvicorn jobconnect.api.app:app --reload --port 8000      # API
python3 frontend/serve.py                                # website at http://localhost:5173
```

Full instructions, Docker, and AWS sandbox deployment: [docs/setup.md](docs/setup.md) and
[docs/DEPLOY_AWS.md](docs/DEPLOY_AWS.md).

## Configuration

Settings come from environment variables or a local `.env` file (never committed); see
[.env.example](.env.example) for every setting with placeholder values. On AWS, secrets
(database URL, session secret) are read from SSM Parameter Store and AWS access comes from
IAM roles, not keys. The website's API address and Google client ID are in
[frontend/config.js](frontend/config.js) and are left as placeholders in this repository.

## Data Notes

This repository does not include real data. Any included datasets are placeholder samples
or illustrative only: synthetic jobs, fictional resumes, and small excerpts of public
O*NET and U.S. Census reference data. Real MDES postings were used in the PoC under MDES
approval and are not included. See [docs/data-notes.md](docs/data-notes.md).

## Usage

1. Open the website and choose a resume file (or a sample resume).
2. Review the ranked jobs; open one to see why it fits, what is missing, and the link to
   the original posting.
3. Correct anything read wrongly and press Update matches; narrow with the search filters.

API examples (OpenAPI docs at `/docs`; contract in [docs/API.md](docs/API.md)):

```bash
curl -F "file=@data/fixtures/sample_resume_nurse.txt" http://localhost:8000/recommendations
python scripts/recommend.py data/fixtures/sample_resume_nurse.txt
```

A walkthrough for demos is in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

## Testing and Evaluation

- 1,084 Python tests (98% coverage) and 52 website tests: `pytest`, `node --test frontend/tests/`
- Resume reading on 80 unseen public resumes: AI reader about 93%, rule-based about 68%
- Ranking on 312 AI-drafted grades for six fictional resumes: NDCG@10 0.675 to 0.769
  across ranker versions (grades still need review by a person)

Details and caveats: [docs/testing.md](docs/testing.md).

## Limitations

This PoC was developed within a limited timeline and controlled environment. It may contain
simplified workflows, mock integrations, limited testing coverage, and prototype user
interfaces. Main gaps: no official MDES data feed, a heuristic (not validated) ranking
model, no load test or formal security, privacy, or accessibility review, and weekly emails
not switched on. See [docs/limitations.md](docs/limitations.md) and
[docs/security-notes.md](docs/security-notes.md).

## Disclaimer

This repository should not be used with production data or in production environments
without additional architecture, security, privacy, testing, and stakeholder review.
JobConnect recommends matches but does not guarantee eligibility, interviews, or hiring.
It is not an official Mississippi Department of Employment Security website.

## License

MIT, see [LICENSE](LICENSE). Third-party notes: PyMuPDF is AGPL-3.0 or commercial (see
[docs/limitations.md](docs/limitations.md)). This project uses information from O*NET
OnLine by the U.S. Department of Labor, Employment and Training Administration
(USDOL/ETA), used under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
license. O*NET is a trademark of USDOL/ETA.

## Contributors

- Niraj Gupta, AI/ML and Recommendation Systems Lead
- Hailey Holsonback, Software Development Lead
- Mississippi State University, Mississippi AI Innovation Hub
- Agency partner: Mississippi Department of Employment Security (MDES)
