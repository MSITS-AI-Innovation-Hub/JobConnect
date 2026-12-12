# Ranking evaluation

How ranker changes are measured: rank the jobs for a few fictional resumes, then score the
top 10 against graded labels.

## Labels

Each label grades how well one job fits one resume:

| Grade | Meaning |
|---|---|
| 3 | Strong fit: the right kind of job at the right level |
| 2 | Reasonable fit: a related role, or the level is a little off |
| 1 | Weak fit: same field, but a different role or a clearly different level |
| 0 | Not a fit |

The labels for real MDES postings live in `data/mdes/eval/labels.json`, which is gitignored
like all collected postings. Never commit them or copy posting text into docs or tests.

The file is JSON: `{"resumes": {"<resume file name>": {"<job id>": grade}}}`. The resumes
are the fictional samples in `data/fixtures/`.

**Status (2026-11-20):** 312 grades for the six sample resumes. One was changed on
2026-11-20: a graduate internship ("pursuing a master's or PhD") for the student sample,
whose bachelor's is expected in 2027, from 2 to 1, because the student cannot apply to it yet;
the 2 had been written when degrees in progress were read as finished. They are draft grades
written by the AI assistant from each job's title and description, not yet reviewed by a
person. Each resume's pool is its top 30 from ranker v2, 12 title-keyword hits, and every
distinct job in the top 20 of the three versions compared below.

## Running it

```bash
# Against a database holding the real jobs, with the local model
DATABASE_URL=sqlite:///path/to/jobs.db python scripts/eval_ranking.py \
    data/mdes/eval/labels.json --embedder local --show
```

For each resume it reports:

- **NDCG@10**: 1.0 means the best possible order of the graded jobs
- **precision**: the share of the top 10 graded 2 or 3
- **weak**: how many of the top 10 are graded 0 or 1
- **unjudged**: how many of the top 10 have no grade
- **graded-only NDCG**: the same with unjudged jobs skipped
- the means with and without the retail resume (nearly all its graded jobs are strong fits,
  so it scores about 1.0 under any order and hides changes for the others)

Scores are per distinct job: postings of the same job at other places (see
`matching/duplicates.py`) count once, with the best grade among them, because the site shows
them as one result. "Present" in a resume means 2026-11-19 (`--as-of`), so results do not
drift with the calendar.

Unjudged jobs count as 0, so grade them before comparing two versions: a version that brings
in good jobs nobody graded yet looks worse than it is. Grade the top 20 of every version
being compared first.

## Results so far

Three versions, scored the same way (per distinct job, every top-20 job graded):

- **v2**: live since 2026-11-18
- **v3 (morning)**: requirements from descriptions, requirements prior, occupation bonus
- **v3**: plus the title match, the requirements cleanup, older occupation names mapped,
  and duplicate postings grouped (2026-11-19)

**Nova (what AWS uses):** the graded jobs only, ranked by each version's real code with
their stored Nova vectors (embedded once with the project lead's OK, a few cents):

| Resume | v2 | v3 (morning) | v3 |
|---|---|---|---|
| Nurse | 0.52 | 0.74 | 0.72 |
| Data analyst | 0.73 | 0.73 | 0.94 |
| Student | 0.48 | 0.55 | 0.45 |
| Software engineer | 0.79 | 0.80 | 0.81 |
| Retail | 0.91 | 0.87 | 0.91 |
| Truck driver | 0.62 | 0.67 | 0.79 |
| **Mean NDCG@10** | **0.675** | **0.725** | **0.769** |
| Mean without retail | 0.628 | 0.695 | 0.742 |
| Weak jobs in the top 10s | 18 | 14 | 13 |

**Local model** (all-MiniLM-L6-v2), all 2,962 real postings ranked:

| | v2 | v3 (morning) | v3 |
|---|---|---|---|
| Mean NDCG@10 | 0.557 | 0.668 | 0.769 |
| Mean without retail | 0.624 | 0.689 | 0.749 |
| Weak jobs in the top 10s | 20 | 16 | 11 |

Retail's v2 score locally (0.22) is what people saw: its top 10 was ten postings of one
store chain's sales associate job.

Strong / Good labels in the top 10 on Nova, v2 to v3: nurse 10/0 to 10/0, data analyst
0/7 to 0/10, student 1/9 to 0/5, software engineer 5/5 to 4/6, retail and truck driver
10/0 to 10/0.

Each of the afternoon's changes turned off on its own (Nova, mean NDCG@10 0.769 with all):

| Turned off | Mean | Main effect |
|---|---|---|
| Title match | 0.735 | truck driver 0.79 to 0.63, data analyst 0.94 to 0.86; student 0.45 to 0.55 |
| Older titles counting less | 0.742 | nurse 0.72 to 0.67, truck driver 0.79 to 0.69 |
| Skipping posting facts | 0.749 | data analyst 0.94 to 0.81; truck driver 0.79 to 0.83 |
| Grouping duplicates | 0.769 | none (scores already count each job once) |

So the title match is a trade-off for the student sample: it lifts jobs that share a word
such as "data" with the student's intern and research assistant titles.

Speed: one ranking request over the 2,962 postings takes about 204 ms locally, against 172 ms
for v2.

What changed in v3, and why:

- **Requirements from the description.** Degree and years of experience are also read from
  the description, only next to the word "experience" and not from sentences about the
  employer or what is preferred.
- **Requirements prior.** One met check ("asks for 1 year of experience") made the
  requirements part a perfect 1.0. Like the skill share, it now starts from a neutral 0.5
  worth two checks.
- **Posting facts are not requirements.** MDES fills the requirements field on nearly every
  posting, mostly with facts: "Occupation:", pay, hours, minimum age. The occupation name
  was read as a required skill on 209 postings ("Customer service" 137 times). Those lines
  are now skipped.
- **Occupation bonus, weight 0.2.** A job in the SOC group of one of the resume's matched
  O*NET occupations is lifted; other jobs are left as they are.
- **Older occupation names.** 235 postings had no SOC code because the feed uses 2010 SOC
  names ("Software Developers, Applications", "Stock Clerks and Order Fillers"); 11 of them
  are now mapped to their O*NET 2019 codes when postings are loaded.
- **Title match, weight 0.1** (suggested by an independent review). How close the posting
  title is to the resume's job titles: shared words, rare words counting more, older roles
  counting less (0.85 for the second title, 0.7 for the third, ...). It gives the
  occupation signal where the feed's codes do not, and the explanation names a close title.
- **Duplicate postings grouped.** Postings with the same employer and title, ignoring store
  numbers, requisition codes, and towns, are one result with a list of the other places
  (nearest first when a place was searched). A short number stays, so "Analyst 3" and
  "Analyst 4" are separate, and postings without a named employer are never grouped. One
  store chain posts the same sales associate job about 670 times.

Tried and not adopted:

- **Counting a non-matching occupation as 0** (weight 0.1). It lowered every tech resume:
  their good jobs are coded in other groups or not at all.
- **Leaving the employer's blurb out of the job vectors.** About even; the blurb tells the
  model the industry. Job vectors are unchanged, so no re-embedding is needed.
- **A wider Nova similarity range.** Real top matches have a cosine of 0.60 to 0.64, above the
  0.60 ceiling, so they all get a meaning score of 1.0. Widening the range ranked worse:
  within one field Nova's small differences are not reliable, and capping them lets the
  other parts decide.
- **Title match by embeddings** (instead of shared words): it lifted lower-level jobs that
  share meaning with an older role. **A low weight for unknown words in posting titles**
  (unit codes such as "ASC" or "PACU"): no gain.
- **Other weights**, **a lift for internships on student resumes**, **an experience-gap
  penalty**: none was a clear win.
- **Lowering the Strong match cutoff.** Lower cutoffs label more weak jobs "strong"; the
  cutoffs stay at 0.75 (Strong) and 0.60 (Good).

Weak spots:

- The student resume (NDCG about 0.4): few internships are posted, many have no occupation
  code or an odd one, and experienced AI jobs rank high on meaning.
- The data analyst sample maps to the Data Scientists occupation, while the feed codes
  analyst jobs elsewhere, so the occupation bonus never applies to it (the title match now
  covers it).
- The nurse still sees a few patient care and nurse technician jobs in the top 10: they share
  "nurse" or "patient care" words and meaning with the resume.
- Skills are matched by exact name only.

Limits:

- Six resumes and one grader (a draft): treat small differences as noise.
- The Nova numbers rank only the graded jobs; the local numbers rank every job. The local
  model reads only the first 256 tokens of a posting.
- The pool was built mostly from these rankers' own results, so a very different ranker
  would need new grades before its numbers mean much.
