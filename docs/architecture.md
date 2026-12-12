# Architecture

![JobConnect architecture](images/architecture.png)

The diagram source is [images/architecture.svg](images/architecture.svg).

## Components

| Component | Code | What it does |
|-----------|------|--------------|
| Website | `frontend/` | Plain HTML, CSS, and JavaScript with no build step. Upload a resume (or build one), see ranked jobs with reasons, browse and search all jobs, optional sign-in. Talks only to the API ([API.md](API.md)). |
| API | `src/jobconnect/api/` | FastAPI app: resume upload, recommendations, job browsing, accounts. Validates file type and size. |
| Resume reading | `src/jobconnect/resumes/` | Text from PDF (PyMuPDF), Word (python-docx), or text. Two readers: rule-based (no external calls) and an AI reader (Claude Sonnet 4.5 on Amazon Bedrock). Scanned PDFs are read from page pictures by the AI reader. |
| Occupations | `src/jobconnect/occupations/` | Maps resume job titles and skills to official O*NET-SOC `.00` occupation codes from a local O*NET catalog. |
| Jobs | `src/jobconnect/jobs/` | Job sources (`fixture` for synthetic samples, `mdes` for collected postings), loading into the database, expiry, search, distance filter. |
| Matching | `src/jobconnect/matching/` | Embeddings, skill and requirement checks, ranking, grouping of duplicate postings, plain-language explanations. |
| Accounts | `src/jobconnect/accounts/` | Google sign-in, saved resume and profile, saved jobs, weekly email (built, not switched on). |
| Deployment | `Dockerfile`, `deploy/`, `scripts/` | Container image, IAM policy templates, network script, scheduled refresh task, image push. |

## Request flow: upload a resume

1. The website sends the file to `POST /recommendations`.
2. The API checks the type and size, then extracts the text.
3. Email addresses and phone numbers are replaced with placeholders. The AI reader returns
   job titles, skills, degree, certifications, and dates through a forced tool call (fixed
   JSON structure). Facts not found in the resume text are dropped; years of experience are
   computed in code from the dates. If Bedrock fails, the rule-based reader is used.
4. Job titles and skills are mapped to O*NET occupations.
5. Open jobs are narrowed by the person's filters (place and distance, education, years,
   job type).
6. Each job is scored (weights are renormalized when a part does not apply):

   | Part | Weight | How |
   |------|--------|-----|
   | Meaning | 0.5 | Cosine similarity of resume and posting embeddings (Amazon Nova on AWS, all-MiniLM-L6-v2 locally) |
   | Skills | 0.3 | Share of the posting's skills found in the resume (required skills count double) |
   | Requirements | 0.2 | Degree, years of experience, and license checks |
   | Occupation | +0.2 | Only when the job is in the same occupation group as the resume |
   | Title | +0.1 | Shared words with past job titles, rarer words weighted higher |

   A level factor lowers jobs whose level clearly does not fit (for example a senior role
   for someone with one year of work).
7. Postings of the same job are grouped, the top results are labeled Strong, Good, or Fair
   match (never a percentage), and each comes with a reason built from evidence in the
   resume and posting. Details: `src/jobconnect/matching/rank.py` and
   [RANKING_EVAL.md](RANKING_EVAL.md).

Without sign-in, the resume is processed in memory and not stored.

## Job data flow

A scheduled task (EventBridge Scheduler, 3:00 AM Central, on Fargate) collects new postings
from the public MDES WINGS job search with a gentle collector (one request at a time, a
pause between requests, a request budget, stop on errors), keeps the collected file in S3,
loads it into PostgreSQL, drops postings older than 45 days, and computes embeddings only
for new or changed jobs. See [MDES_JOBS.md](MDES_JOBS.md).

## Deployment context

The PoC ran in an AWS sandbox account (us-east-1): Amplify Hosting for the website, ECS
Express Mode on Fargate (0.5 vCPU, 1 GB, 1 to 2 tasks) behind a load balancer for the API,
RDS PostgreSQL, S3, Bedrock, EventBridge Scheduler, ECR, IAM, SSM Parameter Store,
CloudWatch Logs, and AWS Budgets. Step-by-step setup: [DEPLOY_AWS.md](DEPLOY_AWS.md).

Local development needs no AWS account: SQLite, a local embedding model, the rule-based
reader, and synthetic jobs. See [setup.md](setup.md).
