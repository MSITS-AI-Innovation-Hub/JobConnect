# Setup

This project is **reproducible locally without any real data or AWS account**: it runs on
synthetic sample jobs and fictional resumes. The AWS deployment is **sandbox only** and
needs your own AWS account, Bedrock model access, and, for real job postings, permission
from MDES (see [data-notes.md](data-notes.md)).

## Prerequisites

- Python 3.11 or newer (the container uses 3.12), `pip`, and `venv`
- Git
- About 3 GB of disk for the local embedding model and its libraries
- Optional: Node.js 18 or newer (frontend tests), Docker (container build)
- Optional, for the AI reader and AWS: an AWS account with Amazon Bedrock access to Claude
  Sonnet 4.5 and Amazon Nova embeddings

## Install and run locally

```bash
git clone https://github.com/MSITS-AI-Innovation-Hub/JobConnect.git
cd JobConnect
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env
```

One-time downloads (public data and model, not stored in Git):

```bash
python scripts/load_onet.py        # O*NET occupation catalog (U.S. Department of Labor)
python scripts/download_model.py   # all-MiniLM-L6-v2 embedding model
python scripts/sync_jobs.py        # load the synthetic sample jobs into SQLite
```

Start the API, then the website, in two terminals:

```bash
uvicorn jobconnect.api.app:app --reload --port 8000
```

```bash
python3 frontend/serve.py
```

Open http://localhost:5173 and pick one of the sample resumes in the resume box. API
documentation is at http://localhost:8000/docs.

## Sample execution paths

```bash
pytest -q                                                   # Python tests
node --test frontend/tests/                                 # website tests
python scripts/test_parser.py data/fixtures/sample_resume.txt
python scripts/match_occupations.py data/fixtures/sample_resume.txt
python scripts/recommend.py data/fixtures/sample_resume_nurse.txt
curl -F "file=@data/fixtures/sample_resume_nurse.txt" http://localhost:8000/recommendations
```

## Configuration

All settings come from environment variables or `.env` (never commit `.env`). The full
list with comments is in [.env.example](../.env.example). The main ones:

| Setting | Default | Purpose |
|---------|---------|---------|
| `DATABASE_URL` | `sqlite:///./jobconnect.db` | SQLite locally; `postgresql+psycopg://...` on AWS (stored in SSM Parameter Store) |
| `JOB_SOURCE` | `fixture` | `fixture` = synthetic jobs; `mdes` = collected postings (needs permission) |
| `EMBEDDING_PROVIDER` | `local` | `local` model or `bedrock` (Amazon Nova) |
| `RESUME_PARSER_TYPE` | `rule_based` | `bedrock_llm` turns on the AI reader (sends resume text without email and phone to Bedrock) |
| `BEDROCK_REGION`, `AWS_BEARER_TOKEN_BEDROCK` | unset | Bedrock access for local testing; on AWS the task's IAM role is used instead |
| `CORS_ALLOW_ORIGINS` | `*` | Set to the website's address in any shared deployment |
| `ACCOUNTS_ENABLED`, `GOOGLE_CLIENT_ID`, `SESSION_SECRET` | off | Optional Google sign-in and saved resumes |

The website reads its settings from [frontend/config.js](../frontend/config.js):
`apiBaseUrl` (the API address when not on localhost) and `googleClientId` (empty hides
sign-in). If you change the API address, also add it to `connect-src` in the
Content-Security-Policy in [frontend/index.html](../frontend/index.html), or the browser
blocks the calls.

To try the AI reader locally, set `RESUME_PARSER_TYPE=bedrock_llm`, `BEDROCK_REGION`, and
a Bedrock API key in `.env`, then run `python scripts/check_bedrock.py`. Each resume costs
about 2 cents.

## Docker

```bash
docker build -t jobconnect-api .
docker run --rm -p 8000:8000 --env-file .env jobconnect-api
```

The image has no PyTorch; set `EMBEDDING_PROVIDER=bedrock` for the meaning score, otherwise
ranking runs on skills and requirements only, with a warning.

## Deploy to an AWS sandbox

Follow [DEPLOY_AWS.md](DEPLOY_AWS.md) step by step: network, IAM roles (templates in
`deploy/`, replace `ACCOUNT_ID` first), ECR image push, ECS Express Mode service, RDS,
S3, Amplify website, budget alert, and the daily job refresh. Expected cost was about
$60-70 a month for the fixed services plus about 2 cents per resume read by the AI reader.

## Known setup issues

- `load_onet.py` downloads the O*NET database from onetcenter.org; without it the API
  starts with a warning and occupation matching is skipped.
- The first request after start can take a few seconds while models load.
- Port 8000 in use: run uvicorn with `--port 8001` and set the website's API address to
  match (see `frontend/README.md`).
- Express Mode needs `containerPort 8000` and health check path `/health`; its defaults
  differ (see DEPLOY_AWS.md).
- Bedrock model access is per account and region; organization policies (SCPs) can block
  it even when IAM allows it.
