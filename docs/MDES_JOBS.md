# Real MDES Jobs

JobConnect can load real job postings from the public MDES job search (WINGS,
https://wings.mdes.ms.gov). This page explains the permission, how the site works, how the
collector reads it, and how the postings are loaded into the database.

The examples below are made up (for example "Example Health Center", job ID 900001).
Collected postings are real data. They live in `data/mdes/`, which is ignored by git and
by Docker, and they are never committed or copied into docs.

---

## Permission

- MDES approved pulling job postings from the public MDES job search for JobConnect,
  as reported by the project lead on 2026-11-17. The reason given: the project is being
  built for MDES and will move into their system after the demo.
- The approval email itself was not seen by the developer.
- `https://wings.mdes.ms.gov/robots.txt` says `Disallow: /` for all crawlers. The collector
  runs only under this approval, and it is deliberately gentle (see "Collecting").
- The approval covers this job search only. Do not point the collector at other sites.

---

## How the MDES job search works

Findings from 2026-11-17:

- There is no API, feed, export, or sitemap.
- A search needs a keyword. There is no "all jobs" option.
- A statewide title search for a single letter matches titles with a word that starts with
  that letter. Statewide counts on that day:

  | Letter | Jobs matched |
  |--------|--------------|
  | a | about 8,450 |
  | o | 4,227 |
  | e | 3,280 |
  | i | 2,699 |
  | u | 604 |

- Results come 10 per page and can be sorted newest first.
- Each job has a stable page: `https://wings.mdes.ms.gov/wings/job/<ID>`.
- Postings come from three places:
  - NLx (the National Labor Exchange): IDs start with `NLX`
  - the State Personnel Board (SPB): often no description, only map coordinates
  - MDES directly: numeric IDs
- About 85 new postings a day appear in the "a" search. The last 30 days hold roughly
  2,000 to 2,500 jobs.

---

## Collecting

Code: `scripts/collect_mdes.py` and `src/jobconnect/jobs/sources/mdes_wings.py`.

How a run works:

1. It first drops jobs posted more than 45 days ago from the file.
2. For each letter a, e, o, i, u, then c, d, t, s, r, m, n, p, l (in that order), it runs a statewide title search,
   newest first, and reads the results pages. The consonants catch titles with no word
   starting with a vowel, such as "Truck Driver", "Cook", "CNA", or "RN".
3. It stops a letter when postings are older than the window (default 30 days). A job
   found under an earlier letter is skipped.
4. For each job not already collected, it fetches the job's own page, in a separate
   browsing session: the site keeps only a few recent steps per session, so opening job
   pages in the search's own session ends the search after about five of them.
5. It stops the run after the cap of new jobs (default 3,000 per run), or if a results
   page comes back empty partway through a search.

How it stays gentle:

- One request at a time, with 3 seconds between requests (`--delay`, at least 1).
- If the site answers "busy" (HTTP 429, 502, 503, or 504), it waits 60 seconds and tries
  that request once more; a second busy answer stops the run.
- A budget of 6,000 requests per run (`--budget`).
- A JobConnect User-Agent that names the project.
- Otherwise it stops at the first network error, non-200 answer, or maintenance page, and
  when a results page comes back empty partway through a search.

Where the data goes:

- Each job is appended to `data/mdes/collected.jsonl` (setting `MDES_STORE_PATH`), one job
  per line: `job_id`, the `listed` fields from the results page, the `detail` fields from
  the job page, and `collected_at`.
- A job already in the file is never fetched again, so a stopped run resumes where it
  left off. Just run the same command again.

How long it takes:

- The first full run is about 2,800 requests, or 2.5 to 3 hours at 3 seconds each.
- A daily top-up (`--window-days 3`, as the scheduled task runs it) takes a few minutes.

Commands:

```bash
source venv/bin/activate

# A small sample first (stops when the file holds 50 jobs)
python scripts/collect_mdes.py --max-jobs 50

# Full collect: last 30 days, up to 3,000 new jobs
python scripts/collect_mdes.py

# Daily top-up: only postings from the last 2 days
python scripts/collect_mdes.py --window-days 2
```

---

## What is collected

Each collected job becomes one job record (`to_raw_record` in `mdes_wings.py`):

| Field | Where it comes from |
|-------|---------------------|
| `source_job_id` | The WINGS job ID (for example 900001) |
| `title` | The job page heading, else the results item |
| `company` | The job page, else the results item (for example "Example Health Center") |
| `location` | "City, MS" from the results item or job address, else the nearest town (*) |
| `description` | The job page description |
| `requirements` | Built text, see below |
| `soc_code` | The job's occupation title matched to the O*NET catalog (`.00` codes only) |
| `employment_type` | Full-time, part-time, or temporary, from the job type or hours |
| `remote_type` | "remote" for remote jobs or jobs listed in "Work At Home" |
| `apply_url` | The MDES job page, so people apply through MDES |
| `posted_at` | The posted date from the results list |
| `expires_at` | Posted date plus 45 days |
| `is_synthetic` | Always false |

(*) The nearest Mississippi town to the job's map point, if one is within 25 miles.

The requirements text is built from:

- Qualification sections of the description, under "Required:" and "Preferred:".
  Required headings include Qualifications, Minimum Qualifications, Education, Required
  Skills, Experience, and Licenses. Preferred headings include Preferred Qualifications
  and Desired Skills. This lets the degree, experience, and license checks read them.
- The occupation title, pay range, weekly hours, driver's license, and minimum age.

A made-up example of the built text:

```
Required: Associate degree in nursing
2 years of clinical experience
Preferred: BLS certification
Occupation: Registered Nurses
Pay: $24.00 to $31.00 per hour
Work hours per week: 40
Driver's license required.
Minimum age: 18
```

Older postings are not swept from the site. A job is hidden once its `expires_at` passes:
it is left out of search right away and marked inactive at the next sync.

Results on the first 60 real jobs collected on 2026-11-17:

- All 60 had a mapped Mississippi location and a description.
- 56 of 60 matched an O*NET code.
- After reading the qualification sections:

  | Found in the posting | Before | After |
  |----------------------|--------|-------|
  | Degree requirement | 0 | 18 |
  | Years of experience | 0 | 15 |
  | Required skills | 3 | 22 |

---

## Loading

`JOB_SOURCE` picks what `scripts/sync_jobs.py` and the container start (`scripts/start.sh`)
load:

- `fixture` (default): the 36 synthetic sample jobs
- `mdes`: the postings in `data/mdes/collected.jsonl`

Load collected postings:

```bash
python scripts/load_onet.py    # once; without the catalog, jobs get no SOC code
python scripts/sync_jobs.py --source mdes --force
```

- Loading MDES jobs retires the synthetic fixture jobs: they are marked inactive
  (`JobRepository.retire_source`). This happens only after a successful sync that was not
  skipped, which is why the command uses `--force`.
- The MDES source is not a full snapshot. A job missing from the file is not deactivated;
  jobs leave through `expires_at`.
- Embeddings are computed after the sync, as for any source.
- The old placeholder `src/jobconnect/jobs/sources/mdes_api.py` and the `MDES_API_URL` and
  `MDES_API_KEY` settings were removed.

---

## Running it regularly

Since 2026-11-17 a scheduled AWS task runs `scripts/refresh_mdes.py` once a day at 3:00 AM
Chicago time (setup in `docs/DEPLOY_AWS.md`, step 12). Each run:

1. Downloads the collected file from S3 (`MDES_STORE_S3_URI`,
   `job-data/mdes/collected.jsonl` in the resume bucket) into `var/mdes/collected.jsonl`
   (`MDES_STORE_PATH`). The container image never holds collected postings.
2. Collects postings from the last 3 days that are not in the file, and drops postings older
   than 45 days.
3. Uploads the file back to S3 if it changed, even if the collector stopped early.
4. Loads the file into the database, retires the synthetic sample jobs, and computes
   vectors for new jobs.

The API service also runs with `JOB_SOURCE=mdes`, so a restart loads the same file.

Run the same steps locally (without `MDES_STORE_S3_URI` it uses only the local file):

```bash
python scripts/refresh_mdes.py
python scripts/refresh_mdes.py --no-collect      # only load the file and vectors
```

Going live also changed:

- The demo notice is off (`frontend/config.js`, `demoNotice`).
- The About page describes the real MDES postings (`frontend/js/about.js`).
- The demo script (`docs/DEMO_SCRIPT.md`).

Still to revisit: the weekly email guard in `scripts/send_digests.py`, which holds emails
that contain sample jobs.

---

## Limits and known gaps

- A title whose words all start with letters outside the 14 searched (for example
  "Key Holder" or "Welder") is not found. How many postings this misses is not measured.
- SPB postings often have no description, so there is little text to match on.
- The O*NET match is an exact title match. 4 of the first 60 jobs got no code.
- The location comes from the posting; a posting with no city, no address, and no map
  point within 25 miles of a Mississippi town gets no location.
- `expires_at` is a fixed 45 days after posting. A job filled earlier stays listed until
  then; a job open longer is hidden early.
- The collector reads the site's HTML. A change to the site's layout can break it; a run
  that finds no search form stops with a message.

---

## Files

All code paths are under `src/jobconnect/` unless they start with `scripts/` or `data/`.

| File | Purpose |
|------|---------|
| `jobs/sources/mdes_wings.py` | Page parsing, gentle client, collector, `MdesWingsSource` |
| `scripts/collect_mdes.py` | Collect new postings into the file |
| `scripts/refresh_mdes.py` | The daily task: S3 download, collect, upload, load, vectors |
| `jobs/sources/mdes_s3.py` | Download and upload the collected file to S3 |
| `scripts/sync_jobs.py` | Load a source into the database (`--source mdes`) |
| `config.py` | `job_source` (`JOB_SOURCE`), `mdes_store_path` (`MDES_STORE_PATH`) |
| `jobs/places.py` | `PlaceIndex.nearest`: the closest Mississippi town to a map point |
| `jobs/repository.py` | `retire_source`: marks the sample jobs inactive |
| `data/mdes/collected.jsonl` | Collected postings (real data; not in git or Docker) |
