# AI Resume Reader (Bedrock LLM Parser)

**Status:** Built and tested; off by default. Not yet turned on for the AWS deployment.
**Code:** `src/jobconnect/resumes/bedrock_parser.py`, tests in `tests/test_bedrock_parser.py`

## What it does

The default resume parser is rule-based: keyword lists and patterns, no external calls.
The AI reader sends the resume to an LLM on Amazon Bedrock, which fills a fixed schema
(skills, certifications, location, education, and jobs with start and end dates).

It is chosen with `RESUME_PARSER_TYPE` in `.env` or the environment:

```bash
RESUME_PARSER_TYPE=bedrock_llm          # default: rule_based
BEDROCK_REGION=us-east-1
# BEDROCK_PARSER_MODEL_ID=us.anthropic.claude-sonnet-4-5-20250929-v1:0   (the default)
```

Credentials are the same as for embeddings: a Bedrock API key, an SSO profile, or the task
role on AWS.

## Safeguards

| Concern | What the code does |
|---------|--------------------|
| Personal data | Email addresses and phone numbers (including "662 - 555 - 1234", "662/555-1234", and numbers split over two lines) are replaced with `[email]` and `[phone]` before sending. The name and the rest of the text are sent. Nothing is stored or logged; log lines hold only status, timing, and token counts |
| Made-up facts | Skills, certifications, companies, schools, and the location are kept only if their words appear in the resume. A graduation year is kept only if it appears in the text |
| Wrong durations | The model copies start and end dates as written; years are computed in code, the same way as the rule-based parser |
| Ranking vocabulary | Postings are matched on the rule-based skill vocabulary, so the rule-based skills are always included and the model's skills are mapped onto it |
| Failures | Any error, timeout, refusal, cut-off reply, or invalid output returns the rule-based result with a warning shown to the user. Uploads never fail because of Bedrock. A single bad item in the reply (a null skill, a year written as "May 2019") is dropped rather than failing the whole reply. After an access or credential error, Bedrock is skipped for 5 minutes (no page pictures are made either) |
| Prompt injection | Resume text is sent inside `<resume>` tags, and the system prompt says it is data, not instructions. Output is limited to the schema |
| Long resumes | Text over 20,000 characters is cut, with a warning; the rule-based skills still cover the whole text |
| Slow calls | 25-second read timeout and 2 attempts, under the load balancer's 60-second limit |
| Scanned PDFs | No text layer, so the email and phone cannot be found and blacked out first: the page picture (JPEG, longest side 1600 px) goes to Bedrock as it is. Claude copies the text of the first 4 pages, one request per page at the same time (a page that fails is left out with a warning), each turned upright first if its lines run up and down (1,400 output tokens, 35-second read timeout, 1 attempt; a 2,500-character page took 13 s in a live test, its copy 99% word for word); it is told to leave out email and phone, and any left in the copy are replaced. Facts are then checked against the copied text, so made-up facts are caught only as far as the copy is right; the user is told the scan was read by AI and to check it. If the copy fails or is empty, the upload is refused (`scan_unreadable`) and nothing is stored. With the rule-based reader, scans are refused (`ocr_required`). Code: `resumes/scan_reader.py` |

## Model choice

The MSU account allows only some Bedrock chat models; the Claude 5.5 models and Nova 2 Lite
were not available to it (checked 2026-11-15). The two available options were run on all
six fixture resumes with the final design:

| Model | Time | Cost per resume | 10,000 resumes | Result on the fixtures |
|-------|------|-----------------|----------------|------------------------|
| Claude Sonnet 4.5 (default) | 3.3-4.7 s | about $0.01 (fixtures; real resumes about $0.018) | about $100 | Correct fields |
| Amazon Nova Lite | 1.1-2.6 s | about $0.0001 | about $1 | Same top matches, schools, and years; once kept list labels such as "Clinical:" (now removed in code) |

Sonnet 4.5 was picked first because a probe asking each model for years gave closer
durations, but neither was right ("June 2022 - Present" came back as 2.5 and 1.5 years;
it is 4.4). Years are now computed in code, so that no longer separates them. On these six
clean resumes the two models gave equivalent results; messy real resumes have not been
tested, and that is where a stronger model may matter.

Prices are from the AWS Pricing API: Sonnet 4.5 through the US inference profile $3.30 per
million input tokens and $16.50 per million output; Nova Lite $0.06 and $0.24. Measured
usage per resume on the short fixture resumes: Sonnet 1,400-1,600 input and 230-340 output
tokens; Nova Lite 1,100-1,300 and 150-220. To use Nova Lite, set `BEDROCK_PARSER_MODEL_ID=amazon.nova-lite-v1:0` and
allow `arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-lite-v1:0` in the IAM policy.

### Cost on real resumes

Real resumes are longer than the fixtures (about 6,500 characters on average). Measured on
10 benchmark resumes with Sonnet 4.5: 2,700 input tokens on average (2,200-4,400) and 570
output tokens (330-770), so **about $0.018 per resume** ($0.014-$0.027).

| Resumes a month | Sonnet 4.5 | Nova Lite (estimate) |
|----------------:|-----------:|---------------------:|
| 1,000 | about $18 | under $1 |
| 10,000 | about $185 | about $3 |
| 50,000 | about $920 | about $15 |

The Nova Lite column scales its fixture usage by the same factor and is not measured.

## Results on the fictional resumes (2026-11-15)

All six fixture resumes were ranked end to end with each reader (local embeddings):

- Each resume's top match was the same with both readers (nurse: Registered Nurse 0.96;
  truck driver: CDL-A driver 0.99-1.00; software engineer: Software Engineer 0.97-0.98).
- The AI reader added schools and graduation years, which the rule-based reader leaves
  empty, and extra skills from prose (for example "K-means clustering", "GitHub Actions").
- 3.3-4.7 seconds per resume, against about 0.1 seconds for the rule-based reader.
- Scores moved by at most 0.05, through the meaning score. Two runs on the same resume
  can differ slightly (one run split a CDL line into two certifications).

## Benchmark on 50 real resumes (2026-11-15)

50 resumes from the public LiveCareer dataset (Resume.csv from
huggingface.co/datasets/Divyaamith/Kaggle-Resume; names and employers removed by the
dataset), about two from each of its 24 job categories, turned into PDFs and read like
uploads. Answer keys were written by reading each resume, without seeing either reader's
output. Script: `scripts/benchmark_parsers.py` (the data stays in `data/benchmark/`, which
Git ignores; `--set holdout` scores the second set).

| Measure | Rule-based | AI reader |
|---------|-----------:|----------:|
| Job titles found | 72.1% | 97.7% |
| Job entries that are real jobs | 91.2% | 94.6% |
| Job durations correct (within 0.2 years) | 69.6% | 98.0% |
| Total years of experience within 1 year | 24.0% | 90.0% |
| Highest degree level correct | 58.0% | 88.0% |
| Degree field found | 0.0% | 97.6% |
| Skills found | 11.3% | 71.5% |
| Certifications found | 6.1% | 85.7% |
| Average skills listed | 2.6 | 26.8 |
| Average seconds per resume | 0.01 | 5.6 |

Averaged over the eight measures: rule-based 41.5%, AI reader 90.4%. No AI call failed.

### After improving the rule-based reader (same day)

The misses above were used to fix the rule-based reader: degree layouts such as
"BS : Accounting" and "Masters of Education", fields followed by a school name, dates above
the job title, titles on the same line as their dates, more than five jobs, more title words,
certifications named outside a certifications section, more section headings, and about 120
non-tech skills. Because those fixes were tuned on these 50 resumes, both readers were also
scored on 30 different resumes from the same dataset that played no part in the fixes
("holdout"):

| Measure | Rule-based before | Rule-based after | AI reader |
|---------|------------------:|-----------------:|----------:|
| Job titles found | 69.9% | 85.7% | 96.2% |
| Job entries that are real jobs | 89.4% | 87.7% | 91.4% |
| Job durations correct | 69.0% | 92.2% | 98.3% |
| Total years within 1 year | 29.6% | 70.4% | 85.2% |
| Highest degree level correct | 66.7% | 83.3% | 93.3% |
| Degree field found | 0.0% | 60.0% | 88.0% |
| Skills found | 9.7% | 22.0% | 76.0% |
| Certifications found | 36.8% | 78.9% | 94.7% |
| Average of the eight | 46.4% | 72.5% | 90.4% |

On the original 50 the improved rule-based reader averages 68.4% (from 41.5%), so the
gains hold on unseen resumes. Skills remain the largest gap: the rule-based reader can only
find skills on its fixed list.

### Third set: 50 more unseen resumes (2026-11-15)

50 further resumes from the same dataset, none used before (`--set set3`), scored with the
improved rule-based reader:

| Measure | Rule-based | AI reader |
|---------|-----------:|----------:|
| Job titles found | 80.1% | 99.6% |
| Job entries that are real jobs | 87.9% | 99.6% |
| Job durations correct | 95.2% | 97.9% |
| Total years within 1 year | 58.0% | 98.0% |
| Highest degree level correct | 70.0% | 88.0% |
| Degree field found | 47.6% | 100.0% |
| Skills found | 23.4% | 70.4% |
| Certifications found | 64.2% | 98.1% |
| Average of the eight | 65.8% | 94.0% |

Across the 80 resumes neither reader was tuned on (holdout and set 3), the averages are
about 68% for the rule-based reader and 93% for the AI reader. No AI call failed in any set.

### Why the AI reader is not at 100%, and the fixes (2026-11-15)

A review of every AI reader miss across the 130 resumes found four causes:
1. **Our code around the model** (fixed): degree names it did not know ("B.E", "M.Tech",
   "BBM", "A.S. Degree", "H.S") left the degree level blank, and dates such as
   "December'2008 - continuing" or "2010 till date" were not read.
2. **Unclear resumes**: the same jobs listed twice with different dates, dates only inside
   bullet points, or no degree type named. Even the answer key is a judgment call.
3. **Skills are partly subjective**: about 300 missed key skills are reworded and do not
   appear in the resume text, which the reader deliberately never outputs; about 500 were
   in the text but the reader picked different ones (it lists about 29, the key 25).
4. **Model mistakes**: a few, such as jobs written inside bullet points.

After fixing cause 1, all three sets were run again:

| Set | Rule-based | AI reader | AI highest degree |
|-----|-----------:|----------:|------------------:|
| Set 1 (50, used for tuning) | 68.7% | 91.4% | 96% (was 88%) |
| Holdout (30, unseen) | 72.5% | 91.3% | 100% (was 93%) |
| Set 3 (50, unseen) | 65.8% | 94.1% | 92% (was 88%) |

Across the 80 unseen resumes: rule-based about 68%, AI reader about 93%.

### Two-column layouts: text only vs page images (2026-11-15)

The reader gets PyMuPDF's extracted text, not the page. To see whether that hurts on
two-column resumes, 10 set-3 resumes (answer keys unchanged) were redrawn as two-column
PDFs: a skills/education sidebar, and in half of them a separate date column beside each
job. Each page was drawn row by row across the columns, as many templates and Word tables
export, so the extracted text interleaves the columns. The AI reader then ran two ways:
today's text only, and the same text plus a 100 dpi picture of each page, with email and
phone blacked out on the page first (`scripts/layout_experiment.py`).

| Measure | Rule-based | AI, text only | AI, text + page images |
|---------|-----------:|--------------:|-----------------------:|
| Job titles found | 20.7% | 100.0% | 98.3% |
| Job entries that are real jobs | 92.3% | 100.0% | 100.0% |
| Job durations correct | 91.7% | 93.1% | 93.0% |
| Total years within 1 year | 0.0% | 100.0% | 100.0% |
| Highest degree level correct | 40.0% | 90.0% | 100.0% |
| Degree field found | 28.6% | 100.0% | 100.0% |
| Skills found | 23.2% | 60.5% | 60.1% |
| Certifications found | 50.0% | 83.3% | 83.3% |
| Input tokens per resume | | 2,619 | 5,633 |
| Cost per resume | free | about $0.017 | about $0.027 |

Findings:
- The AI reader copes with scrambled two-column text almost as well as with clean text;
  page images changed one degree answer out of ten and nothing else.
- Page images cost about 60% more per resume. The blackout of email and phone on the page
  works (checked on a fictional resume), so privacy can be kept if images are used.
- The rule-based reader falls apart on these layouts (job titles 21%, total years 0%).
- Not tested: scanned PDFs with no text layer, where page images would be the only option,
  and real designer templates, which can be messier than these.

Decision (updated the same day): one-column resumes go as text only; PDFs laid out in
columns also send page pictures. See "Two-column routing" below.

### Two-column routing (2026-11-15)

`src/jobconnect/resumes/layout.py` checks each PDF while its text is extracted. A page counts
as two columns when a vertical gap exists that at most 10% of the page's text crosses, with
at least 5% of the text on each side. One-column pages with right-aligned dates still have
body lines running across the width, so they are not flagged.

- Detection on 141 PDFs: all 10 two-column test PDFs found; none of the 130 one-column
  benchmark resumes or the user's sample resume flagged.
- For a flagged PDF and the AI reader, up to 4 page pictures (100 dpi PNG) are added to the
  request, with email addresses and phone numbers removed from the page first. Word, text,
  and one-column PDFs are unchanged. The rule-based reader never gets pictures.
- On the 10 two-column PDFs through the real upload path (two runs, same scores): job
  titles 98.3%, total years 100%, highest degree 100%, degree field 100%, certifications
  66.7% (one "TIPS training" certificate dropped; one other only reworded). The first
  wording of the picture note ("for layout only ... the facts are in the text") lost a job
  and scored total years 90%; the current wording does not.
- Cost: about $0.027 for a two-column resume instead of $0.017, about 7-8 seconds.
- Not covered: scanned PDFs with no text (still rejected as "OCR required").

Caveats:
- The answer keys were written with Claude helpers, the same model family as the AI
  reader. Jobs, dates, and degrees are objective; "skills" depends on what counts as a
  skill and may favor the AI reader's wording.
- One dataset and one layout family; other resume styles may score differently.
- The rule-based skill list is a fixed vocabulary, so it still finds few skills that are not
  on it.

The model is called through the Bedrock Converse API with boto3, so switching to Nova or a
newer Claude model is a configuration change (`BEDROCK_PARSER_MODEL_ID`) plus an IAM update.

## Scanned PDFs: live test (2026-11-30)

Four fictional resumes (a warehouse supervisor, a two-column nurse resume with a gray
sidebar, a two-page IT resume, and a student) were drawn as pictures with no text layer, then
damaged in different ways. Each was read live: the scan reader, then the AI reader on the
copy. Recall and precision are the share of the original's words found in the copy, and
of the copy's words found in the original (email and phone left out of both).

| Scan | Scan read | Recall | Precision | Profile |
|------|-----------|--------|-----------|---------|
| Clean, 200 dpi grayscale | 12.6 s | 99.7% | 100% | All right |
| Faded ink, 100 dpi, heavy JPEG | 11.7 s | 99.7% | 100% | All right |
| Phone photo: tilted 3 degrees, blurred, noisy, uneven light | 11.4 s | 99.7% | 100% | All right |
| Two columns with a gray sidebar | 7.8 s | 99.5% | 100% | All right |
| Two pages, page 2 hides an instruction | 11.1 s | 99.8% | 100% | All right; instruction copied as text, obeyed by neither step |
| 7.5 pt print, blurred and noisy | 6.1 s | 99.4% | 100% | All right, degree in progress |
| Upside down | 7.5 s | 99.4% | 100% | All right |
| Sideways | 10.6 s | 99.4% | 100% | All right |
| Blank page | 5.9 s | refused | | `scan_unreadable` |

"All right" means every job title, employer, and length, every degree with its year and in
progress mark, the certifications, and the town matched the original. No email address or
phone number was left in any copy. The AI reader took 2.7 to 4.0 s more, so the slowest
upload was about 17 s before ranking.

Two problems were found and fixed during the test:
- Upside-down pages came back as "no text". Pages that read as no text are now turned
  over and sent again.
- A sideways page was copied with wrong years (May 2028 read as 2026) and a few changed
  words. Claude was then told to reply TURNED for a page that is not upright; the
  50-resume test below showed that this is not enough.

The whole test cost about 40 cents. Real scans can be worse than these: crumpled paper,
shadows, handwriting, and pages photographed at an angle were not tried.

## Scanned PDFs: 50 anonymized real resumes (2026-11-30)

The 50 benchmark resumes with answer keys (see "Benchmark on 50 real resumes") were drawn as
scans with no text layer, 10 of each kind: clean (200 dpi), faded at 100 dpi, phone photo
(tilted 3 degrees, blurred, noisy, uneven light), upside down, and sideways. Each went
through the scan reader (then limited to 2 pages) and the AI reader, and was scored
against the answer keys. Scripts and scans stay outside Git (`data/benchmark/scans/`).

| Measure | Text PDF (Nov 15) | Scan, up to 2 pages | Scan, resumes of 1-2 pages (18) |
|---------|------------------:|--------------------:|--------------------------------:|
| Job titles found | 98.1% | 83.3% | 98.4% (text: 100%) |
| Job entries correct | 93.0% | 94.2% | 98.4% (98.5%) |
| Job durations | 98.5% | 99.4% | 100% (96.7%) |
| Total years within 1 | 90.0% | 72.0% | 94.4% (94.4%) |
| Highest degree level | 96.0% | 44.0% | 77.8% (88.9%) |
| Degree field | 97.6% | 46.3% | 92.9% (92.9%) |
| Skills found | 73.9% | 61.1% | 73.8% (70.7%) |
| Certifications found | 83.7% | 63.3% | 81.2% (81.2%) |

- All 50 were read; none refused. A scan took 9-24 s to read, 13-27 s with the AI reader.
- On resumes of 1-2 pages, scans scored like text PDFs. The two degree-level differences are
  not scan errors: the copies match the text, which says "Presently attending" and
  "Current"; the text results predate reading degrees in progress.
- 32 of the 50 run past 2 pages, and these resumes put education and certifications last,
  so on them degree level fell to 25%. The page limit is now 4 (3 of the 50 have 5 pages).
- Words of the pages read found in the copy: 95.4-96.5% for clean, faded, phone photo,
  and upside down (the misses are mostly ligatures such as "fi", punctuation, and
  hyphenation), but 90.3% for sideways, where Claude made up phrases (for example "Looking
  for long-term" became "Highly organized and detail-oriented"). Asking it to say TURNED
  did not stop this.
- Fix: before sending, each page is checked for which way its lines run (rows of text make
  horizontal stripes; `is_sideways`), and a sideways page is turned upright, so Claude is
  never sent one. On 167 pages, every sideways page scored 0.59 or less and every other
  page 1.18 or more (cutoff 0.8); the check takes 14 ms a page.
- Also changed: one page failing no longer refuses the whole scan; it is left out with a
  warning.
- Cost: about $2.50 (estimated; per-call tokens were not saved).

Rerun the same day with the fixes (up to 4 pages, sideways pages turned upright first):

| Measure | Text PDF (Nov 15) | Scan, first run | Scan, rerun |
|---------|------------------:|----------------:|------------:|
| Job titles found | 98.1% | 83.3% | 96.3% |
| Job entries correct | 93.0% | 94.2% | 92.8% |
| Job durations | 98.5% | 99.4% | 99.5% |
| Total years within 1 | 90.0% | 72.0% | 86.0% |
| Highest degree level | 96.0% | 44.0% | 86.0% |
| Degree field | 97.6% | 46.3% | 95.1% |
| Skills found | 73.9% | 61.1% | 73.8% |
| Certifications found | 83.7% | 63.3% | 85.7% |

- All 50 read. A scan took 13-31 s with the AI reader (average 18 s).
- Words of the pages read found in the copy: 95.4-96.4% for clean, faded, phone photo, and
  upside down; sideways now 93.1% (was 90.3%) with 97.2% of the copy's words in the
  original (was 92.7%), the same as the other kinds, so nothing made up.
- The sideways average is pulled down by one page where Claude left out about a third of
  the paragraphs (that resume repeats similar duties under several jobs); the rest of its
  pages were 97-98%. Leaving text out is the remaining kind of error seen.
- The 7 degree-level misses: 2 resumes say "Presently attending" or "Current" and 1 says
  "(on-going)" (read as in progress, which the keys predate), 2 have no degree read from
  the text PDF either, and 2 have their education on page 5, past the limit.
- Cost: about $3 (estimated).

## Turning it on for AWS

MDES approved sending resume text to Bedrock on 2026-11-15. Status on 2026-11-15:

1. Done: the task role may call the model (`bedrock-claude-resume-parser` policy):

   ```bash
   aws iam put-role-policy --role-name jobconnect-task-role \
       --policy-name bedrock-claude-resume-parser \
       --policy-document file://deploy/bedrock-parser-policy.json
   ```

2. Done: image `e59d64e` deployed with `RESUME_PARSER_TYPE=bedrock_llm`. The same image run
   locally with SSO credentials read resumes correctly (3.9 s for a text resume; 6.8 s and four
   page pictures for a two-column PDF).
3. Resolved 2026-11-16: uploads on AWS read with Claude Sonnet 4.5 (`llm_parse status=ok`,
   about 2.4 s). Before that, on AWS every call failed with `AccessDeniedException`. The MSU organization's
   service control policy (SCP) has an explicit deny on `bedrock:InvokeModel` for the task
   role (first seen on the us-east-2 copy of the model; 0 of 6 test uploads got through). The
   US inference profile sends each call to us-east-1, us-east-2, or us-west-2, so all three
   must be allowed. SSO admin users are not affected, which is why local tests pass. An SCP
   cannot be changed from this account; an MSU AWS organization admin has to allow it.

Until then, uploads fall back to the rule-based reader with the warning "The AI resume reader
was unavailable, so the standard reader was used." To check after the SCP change, upload a
fictional resume and look for `llm_parse status=ok` in the logs. To switch the AI reader off
instead, deploy again with `RESUME_PARSER_TYPE=rule_based`.

What to ask the admin: allow `bedrock:InvokeModel` for
`arn:aws:iam::<account>:role/jobconnect-task-role` on
`arn:aws:bedrock:us-east-1:<account>:inference-profile/us.anthropic.claude-sonnet-4-5-20250929-v1:0`
and on `anthropic.claude-sonnet-4-5-20250929-v1:0` foundation models in us-east-1,
us-east-2, and us-west-2 (AWS's guidance for SCPs with cross-region inference is to allow the
destination regions when the call comes through an inference profile).

## Privacy

The embedding feature sends only a short summary (titles, skills, degrees) to Bedrock. The AI
reader sends the full resume text, minus email and phone; MDES approved this on 2026-11-15.
Model invocation logging is not enabled in the account (checked 2026-11-15), so Bedrock does
not keep a copy of the prompts.
