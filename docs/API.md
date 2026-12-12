# JobConnect API Contract

**Status:** Draft for review with the frontend (Milestone 5)
**Interactive docs:** run the server and open `http://localhost:8000/docs`

```bash
uvicorn jobconnect.api.app:app --reload --port 8000
```

All responses are JSON. Times are UTC in ISO 8601 (`2026-11-14T05:41:04Z`). Resumes sent
to the public endpoints are processed in memory and never stored or logged. Signed-in users
can choose to store a resume (see "Accounts" below; off unless `ACCOUNTS_ENABLED=true`). If the optional AI resume reader is on
(`RESUME_PARSER_TYPE=bedrock_llm`), the resume text, without email and phone, is sent to
Amazon Bedrock to be read. For PDFs laid out in columns, pictures of the pages go too, with
email and phone blacked out first; see [BEDROCK_INTEGRATION.md](BEDROCK_INTEGRATION.md).

---

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/recommendations` | Upload a resume, get ranked jobs |
| POST | `/recommendations/profile` | Get ranked jobs for an already parsed (or edited) profile |
| POST | `/resumes/parse` | Upload a resume, get the parsed profile only |
| POST | `/resumes/build` | Make a formatted resume (PDF, Word, or a preview picture) from the resume builder's answers |
| GET | `/jobs` | Browse open jobs without a resume, one page at a time |
| GET | `/jobs/{job_id}` | One job posting |
| GET | `/status` | Is the service ready (jobs loaded, vectors, catalog) |
| GET | `/health` | Liveness check |

Account endpoints (`/auth/google`, `/me...`, `/unsubscribe`) are listed under "Accounts".

There is no public endpoint for loading or syncing jobs. That stays a server-side command
(`python scripts/sync_jobs.py`).

---

## POST /recommendations

`multipart/form-data`:

| Field | Type | Default | Notes |
|-------|------|---------|-------|
| `file` | file | required | `.pdf`, `.docx`, or `.txt`, up to 5 MB |
| `max_results` | int | 5 | 1 to 50 |
| `location` | string | none | City matched against the job location, e.g. `Jackson`; a state after it (`Jackson, MS`, `Jackson Mississippi`) is ignored. A Mississippi ZIP code also works (searched within 25 miles unless `radius_miles` is set) |
| `radius_miles` | int 1-200 | none | Jobs within this many miles of the `location` (a Mississippi city, town, or ZIP code). Without it, only jobs whose location names the city are kept. A place not on the map falls back to the name match, with a warning |
| `q` | string | none | Search words (up to 100 characters): only jobs with one in the title, description, or requirements are ranked, e.g. `nurse`. The ranking itself does not change |
| `include_remote` | bool | true | With a location, also include remote jobs |
| `remote_only` | bool | false | Only remote jobs |
| `education` | string | none | The person's highest education: `high_school`, `associate`, `bachelor`, `master`, or `doctorate`. Jobs that ask for more are hidden, unless they accept equivalent experience |
| `experience_years` | int 0-60 | none | The person's years of work. Jobs that ask for more years are hidden |
| `job_types` | string | none | Only these kinds of jobs, comma-separated: `full_time`, `part_time`, `internship` (internships are told by the title) |
| `stated_only` | bool | false | Also hide jobs that do not state the education, years, or schedule filtered on. Off by default because most postings state none of them |

The education, years, and job type filters run before ranking, so the kept jobs keep their
order and scores. See [Job filters](#job-filters).

```bash
curl -F "file=@data/fixtures/sample_resume_nurse.txt" -F "max_results=5" \
     -F "location=Hattiesburg" http://localhost:8000/recommendations
```

Response: see [sample_recommendation_response.json](sample_recommendation_response.json)
(generated from a fictional resume with `python scripts/make_api_sample.py`).

| Field | Meaning |
|-------|---------|
| `matches` | Ranked jobs, best first (see below) |
| `profile` | What was read from the resume: skills, education, experience, certifications. Show it so users can spot misreads. An education entry has `in_progress: true` when the resume says it is not finished ("Expected May 2028"); its `year` is then the expected year |
| `occupations` | Matched O*NET occupations (`.00` codes), best first. Empty if the catalog is not loaded |
| `warnings` | Plain sentences to show the user when present (e.g. meaning score unavailable) |
| `notice` | Advisory text to show with the results |
| `data_as_of` | When the job data was last refreshed; show as "Listings updated as of ..." |
| `total_jobs_searched` | Active jobs that passed the filters |
| `hidden_by_filters` | Jobs left out by the education, years, and job type filters (0 without them) |
| `resume_education`, `resume_years` | The highest finished education (`high_school` ... `doctorate`) and years of work the resume shows, or `null`; for offering to fill in the filters. A degree in progress counts as the one before it (a bachelor's student: `high_school`) |
| `resume_studying`, `resume_studying_year` | A degree the resume shows in progress (`bachelor` ...) and its expected year, or `null` |
| `processing_time_ms`, `ranker_version`, `embedding_model` | For debugging and reports |

Each item in `matches`:

| Field | Meaning |
|-------|---------|
| `job` | The posting: `id`, `title`, `company`, `location`, `description`, `requirements`, `apply_url`, `posted_at`, `source`, `is_synthetic`, `last_seen_at`, `soc_code`, `employment_type`, `remote_type`, `status` |
| `score` | Match score 0 to 1. **Not** a hiring likelihood. Suggested display: a bar or "Strong / Good / Fair" rather than a percentage |
| `semantic_similarity`, `skill_match`, `requirements_match` | The parts of the score, 0 to 1, or `null` when there was nothing to compare. `skill_match` is the share of the posting's skills found in the resume. For the score, that share is pulled toward a neutral 0.5 when the posting names few skills, and counts as 0.5 when it names none. `requirements_match` averages the degree, experience, and license checks (read from the requirements, or from the description when they state none); for the score it is likewise pulled toward 0.5 when there are only one or two checks. A `null` requirements part leaves the score to the other parts |
| `occupation_fit` | The score of the resume's matched O*NET occupation in the job's SOC group, 0 when the job is in another group, `null` when the job has no code or the resume matched no occupation. Only lifts: a job in a matched group gets it at weight 0.2 (against 0.5 meaning, 0.3 skills, 0.2 requirements); for other jobs it is left out of the score |
| `title_match` | How close the posting title is to the resume's job titles, 0 to 1 (shared words, rare words counting more), or `null` when the resume has no job titles. Counts for 0.1 of the score; a close match (0.5 or more) is named in the explanation |
| `other_openings`, `other_openings_count` | Lower-ranked postings of the same job (same employer and title, ignoring store numbers and towns) at other places: `id`, `title`, `location`, `apply_url`, `distance_miles`, at most 25; the count is the total. `max_results` counts distinct jobs |
| `job_level`, `level_fit` | The level the job title states (`internship`, `senior`, `leadership`, or `null`), and the factor applied to the score: 1, or less when that level clearly does not fit the resume's work experience (for example a leadership role for someone with under 2 years). The explanation then says so |
| `matched_skills` | Skills in both the posting and the resume |
| `missing_skills` | Required skills the resume does not mention |
| `missing_preferred_skills` | Nice-to-have skills the resume does not mention |
| `requirement_checks` | Degree, experience, license, and student checks: `kind` (`degree`, `experience`, `credential`, `enrollment`), `name`, `status` (`met`, `not_met`, `not_found`), `detail`. A degree still in progress does not meet a degree check (half credit when it is expected within about a year). `enrollment` is for postings only current students may apply to: met when the resume shows a degree in progress at a level the posting names |
| `missing_requirements` | Short list for a "You may need" section |
| `explanation` | Plain-language summary of the evidence |
| `distance_miles` | Straight-line miles from the searched place, when `radius_miles` was used; `null` for remote jobs and other searches. Distances run between town centers, so a job in the searched town shows about 0 |
| `job_facts` | What the posting asks for, as read from its text: `education` (e.g. `"bachelor's degree"`, or `null`), `education_strict` (`false` when equivalent experience is accepted), `experience_years` (or `null`), `job_types` (`full_time`, `part_time`, `internship`; empty when it does not say), `student` (e.g. `"current master's or PhD student"` when only current students may apply, else `null`). Show "Not stated" for the missing ones |

Wording: `not_found` means the resume does not say it, not that the person lacks it. Prefer
"not found in your resume" over "missing".

When `job.is_synthetic` is true the posting is made-up test data; show a "Sample data"
label. Link "Apply" to `apply_url` when present.

## POST /resumes/build

JSON body with the resume builder's answers (every part optional); query `format=pdf`
(default), `docx`, or `preview`. Nothing is stored or logged apart from the format, page count,
and timing.

```json
{"name": "Morgan Example", "city": "Tupelo, MS", "phone": "(555) 010-2020",
 "email": "morgan@example.com", "summary": "Dependable shift supervisor ...",
 "jobs": [{"title": "Shift Supervisor", "company": "Example Market", "dates": "2021 - Present",
           "duties": ["Opened and closed the store"]}],
 "skills": ["Customer service"], "certifications": ["ServSafe"],
 "education": [{"degree": "High school diploma", "field": "", "school": "Example High School",
                "year": "2018"}],
 "projects": [{"name": "Store layout refresh", "year": "2024", "link": "",
               "details": ["Planned a new layout that cut checkout lines"]}],
 "awards": [{"name": "Employee of the Month", "giver": "Example Market", "year": "2023"}]}
```

Sections appear in this order, each only when it has something: summary, work experience,
projects, skills, licenses and certifications, education, awards.

`pdf` and `docx` return the file with `Content-Disposition: attachment; filename="Resume -
Morgan Example.pdf"` (the header is exposed to browsers through CORS). `preview` returns
`{"image": "data:image/png;base64,...", "pages": 1}`, a picture of page 1. Limits: name 120
characters, 10 jobs with up to 20 duties each, 10 projects with up to 10 lines each,
10 awards, 60 skills, 30 licenses, 5 schools; more is
`422`.

## POST /recommendations/profile

JSON body. Use it to re-rank after the user edits the profile shown from the upload.

```json
{
  "profile": {"skills": ["CDL", "Hazmat"], "experience": [{"title": "Truck Driver"}],
              "education": [], "certifications": ["Class A CDL"]},
  "max_results": 5,
  "location": "Jackson",
  "include_remote": true,
  "remote_only": false,
  "radius_miles": 25,
  "q": "driver",
  "education": "high_school",
  "experience_years": 2,
  "job_types": ["full_time", "part_time"],
  "stated_only": false
}
```

`q` and the other filters work as in `POST /recommendations`; here `job_types` is a list.

The frontend's resume builder (for people without a resume) also uses this endpoint: the
answers become a profile in the browser. Name, phone, and email are never part of it.

Response: same shape as above, with `profile` set to `null`.

## GET /jobs

Open jobs without a resume, for the "Browse jobs" page. Newest first; with `q`, jobs with a
search word in the title come first. Expired and closed jobs are left out. No sign-in.

Query parameters (all optional):

| Name | Default | Meaning |
|------|---------|---------|
| `q` | none | Words to look for in the title, description, or requirements (up to 100 characters) |
| `location` | none | City or ZIP code, e.g. `Jackson` or `39201` (up to 100 characters) |
| `radius_miles` | none | 1 to 200: jobs within this many miles of `location`. Without it, a city is matched by name and a ZIP code searches 25 miles around it |
| `include_remote` | `true` | Add remote jobs to place results |
| `remote_only` | `false` | Only remote jobs (the place is ignored) |
| `offset` | `0` | Jobs to skip, for later pages (up to 10,000) |
| `limit` | `20` | Jobs per page, 1 to 50 |
| `education`, `experience_years`, `job_types`, `stated_only` | none | As in `POST /recommendations` (`job_types` comma-separated) |

Response:

```json
{
  "jobs": [
    {"job": { "...": "a job posting, as in GET /jobs/{job_id}" }, "distance_miles": 4.2,
     "job_facts": {"education": null, "education_strict": true, "experience_years": 2.0,
                   "job_types": ["full_time"]}}
  ],
  "total": 26,
  "hidden_by_filters": 0,
  "offset": 0,
  "limit": 20,
  "warnings": [],
  "data_as_of": "2026-11-18T16:20:54Z"
}
```

- `total` counts the matching jobs on all pages; ask for the next page with
  `offset = offset + limit` while `offset + limit < total`.
- `distance_miles` is set only when the search used a distance (straight-line miles).
- A place not on the Mississippi map adds a warning and is matched by name instead.
- Bad values (for example `limit=51`) return `422`. The search words are not logged.
- With the education, years, or job type filters, `total` counts the jobs that pass them and
  `hidden_by_filters` the ones left out.

## Job filters

The education, years, and job type filters hide jobs a person does not qualify for or does
not want (`matching/job_filters.py`). They read what the posting states:

- **Education and years** come from the same reading as the requirement checks: the
  requirements, or the description when those say nothing.
- **Schedule** (full or part time) comes from the job feed's job type, or else from the title
  or a labeled line in the description ("Job Schedule: Full time"). A plain "full-time" in the
  text is not used: it is often about pay ("the full-time salary range") or school.
- **Internship** comes from the title: "Intern", "Internship", or "Co-op". Apprenticeships
  are paid jobs and do not count.

Most postings do not say. In the MDES jobs of 2026-11-19, about 31% state a degree, 29% a
number of years, and 54% a schedule. Jobs that do not say are kept by default, and their
`job_facts` show `null` or an empty list; `stated_only=true` hides them too.

## GET /jobs/{job_id}

`job_id` is the `job.id` from a match, e.g. `/jobs/fixture:MS-RN-006`. Closed jobs are
returned with `status: "inactive"`. Unknown id: `404` with code `job_not_found`.

## GET /status

```json
{"jobs_active": 35, "jobs_total": 36, "jobs_without_vectors": 0,
 "data_as_of": "2026-11-14T05:41:04Z", "embedding_model": "amazon.nova-2-multimodal-embeddings-v1:0/1024",
 "occupation_catalog_loaded": true, "warnings": []}
```

---

## Errors

Errors from our checks use one shape; `code` is stable for the frontend, `message` can be
shown to users:

```json
{"detail": {"code": "file_too_large", "message": "File is larger than 5 MB."}}
```

| Status | Code | When |
|--------|------|------|
| 413 | `file_too_large` | Over 5 MB |
| 413 | `request_too_large` | The whole request is over 6 MB; rejected before it is read |
| 415 | `unsupported_file_type` | Not PDF, DOCX, or TXT (including legacy `.doc`) |
| 415 | `content_mismatch` | File content does not match its extension |
| 422 | `empty_file` | No bytes, or no text found |
| 422 | `unreadable_file` | Corrupted or password-protected |
| 422 | `ocr_required` | Scanned PDF without a text layer, and the AI reader is off or paused |
| 422 | `scan_unreadable` | Scanned PDF whose text the AI reader could not copy |
| 404 | `job_not_found` | Unknown job id |

Invalid form or JSON fields (for example `max_results=0`, or a missing file) return FastAPI's
standard `422` body, where `detail` is a list of field errors.

A profile sent in a request body (`POST /recommendations/profile`, `PUT /me/profile`) is
also checked against limits that parsed resumes never exceed (the parser output is cut to
them): at most 500 skills, 200 certifications, 50 education entries, 100 jobs, and 50
warnings; at most 300 characters per
entry (5,000 for a job description); job `years` between 0 and 80. Anything over returns
that standard `422`.

## When parts of the service are unavailable

Recommendations still return `200` with fewer score parts and an explanatory `warnings`
entry:

- Embedding service down or the Bedrock key expired: ranked on skills and requirements only
- A job without a stored vector: that job is ranked without the meaning score (vectors are
  computed by the sync command, never during a request)
- O*NET catalog not downloaded: `occupations` is empty
- AI resume reader (when turned on) unavailable: the profile comes from the rule-based
  reader, with a warning in `profile.warnings`

`/status` shows problems found at startup (model, region, or catalog missing) and jobs
without vectors. It does not call Bedrock, so an expired key or a Bedrock outage only shows
up as a warning on recommendation responses. A stalled Bedrock call can delay a response by
up to about 40 seconds before it falls back.

---

## Accounts (Google sign-in, stored resume, weekly emails)

Off unless `ACCOUNTS_ENABLED=true`; when off, these return `404` with code
`accounts_disabled`. Design and data kept: [ACCOUNTS_PLAN.md](ACCOUNTS_PLAN.md). MDES approved
storing resumes and emailing job matches (2026-11-15).

**Sign-in.** Use Google Identity Services in the browser with our OAuth client ID, then send
the ID token (the `credential` from Google's callback) once:

```javascript
const res = await fetch(`${API}/auth/google`, {
  method: "POST", headers: {"Content-Type": "application/json"},
  body: JSON.stringify({credential: googleResponse.credential}),
});
const {access_token, expires_at, user} = await res.json();
// Later requests:
fetch(`${API}/me`, {headers: {Authorization: `Bearer ${access_token}`}});
```

The token lasts 7 days (`expires_at`). Keep it in memory or `sessionStorage`, not in a cookie.
On `401`, sign in again.

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/auth/google` | `{"credential": "<Google ID token>"}` -> `access_token`, `expires_at`, `user` |
| GET | `/me` | `user`, `preferences`, and `resume` (or `null`) with the stored `profile` |
| PUT | `/me/resume` | Multipart `file` (same rules as uploads). Stores the file and profile, replacing the old ones. `reused: true` when the same file was uploaded before (not read again) |
| PUT | `/me/profile` | JSON `CandidateProfile`: save the user's corrections (`edited` becomes true) |
| GET | `/me/resume/file` | Download the stored original file |
| DELETE | `/me/resume` | Delete the stored file and profile (`204`) |
| GET | `/me/recommendations` | Ranked jobs from the stored profile; query `max_results`, `location`, `include_remote`, `remote_only` (default to the saved preferences when left out; send `location=` empty for anywhere), `radius_miles`, `q`, and the job filters (`education`, `experience_years`, `job_types`, `stated_only`; not saved). Same response as `POST /recommendations` |
| GET | `/me/saved-jobs` | `{"jobs": [...]}`: saved jobs, most recently changed first |
| PUT | `/me/saved-jobs/{job_id}` | `{"status": "applied", "note": "...", "score": 0.81}`: save a job, or change its status and note. `status` is one of `saved`, `applied`, `interviewing`, `offer`, `not_selected` (the user's own record; JobConnect does not apply). `note` up to 1000 characters. `score` is kept from the first save only |
| DELETE | `/me/saved-jobs/{job_id}` | Remove a saved job (`204`, also when it was not saved) |
| PUT | `/me/preferences` | `{"digest_opt_in": true, "digest_location": "Jackson", "digest_include_remote": true, "digest_remote_only": false}` |
| DELETE | `/me` | Delete the account and everything stored about it (`204`) |
| GET, POST | `/unsubscribe?token=...` | Link in each weekly email. GET shows a confirm button (mail scanners open links, so opening it changes nothing); POST turns emails off, also used by mail apps' one-click unsubscribe |

`resume` in `/me` and `PUT /me/resume`:

```json
{"filename": "resume.pdf", "file_type": "pdf", "file_size": 48213,
 "uploaded_at": "2026-11-15T20:01:00Z", "updated_at": "2026-11-15T20:03:10Z",
 "edited": false, "read_by_ai": true, "profile": {"skills": ["..."], "...": "..."}}
```

A saved job:

```json
{"job_id": "fixture:MS-RN-006", "status": "applied", "note": "Called on Monday",
 "title": "Registered Nurse", "company": "Example Hospital", "location": "Hattiesburg, MS",
 "score": 0.81, "saved_at": "2026-11-16T20:01:00Z", "updated_at": "2026-11-16T21:10:00Z",
 "job": {"id": "fixture:MS-RN-006", "...": "..."}}
```

Title, company, and location are copied when the job is saved; `job` is the posting as it is
now, or `null` if it was removed from the job data (the saved job can still be updated).

| Status | Code | When |
|--------|------|------|
| 401 | `not_signed_in` | No `Authorization` header |
| 401 | `session_expired` | Token invalid, expired, or the account was deleted |
| 401 | `google_sign_in_failed` | Google ID token rejected (expired, wrong client ID, unverified email) |
| 503 | `google_unavailable` | Google's signing keys could not be fetched; try again |
| 503 | `sign_in_unavailable` | The server's `SESSION_SECRET` is not set; no account is created |
| 404 | `no_resume` | `/me/profile`, `/me/resume/file`, or `/me/recommendations` before an upload |
| 404 | `job_not_found` | `PUT /me/saved-jobs/{job_id}` for a job that does not exist and was not saved before |
| 409 | `too_many_saved_jobs` | The user already has 200 saved jobs |
| 404 | `resume_file_missing` | `/me/resume/file` when the stored file is gone; upload again |
| 404 | `accounts_disabled` | Accounts are turned off on this server |

Weekly emails are sent by `scripts/send_digests.py` on a schedule, not by the API. Each email
lists up to 5 new matching jobs (never the same job twice) with Strong / Good / Fair labels.

---

## Open questions for the frontend

1. Is `multipart/form-data` upload plus the separate JSON re-rank endpoint the flow you want?
2. Default of 5 results with a "show more" up to 20?
3. How to display the score (bar, label, or number)?
4. CORS: which frontend origin(s) should be allowed? Set with `CORS_ALLOW_ORIGINS`
   (comma-separated); it is `*` (any origin) until we know the frontend's address
