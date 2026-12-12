# JobConnect Demo Script

A walkthrough of about 11 minutes for the December demo. The sample resumes are made-up
people; the jobs are real MDES postings that change every day, so the jobs named below are
not fixed. Choose them shortly before the demo (see "Before the demo").

## Before the demo

- [ ] The site and API are running where the demo will be shown (local:
  `uvicorn jobconnect.api.app:app --app-dir src --port 8000` and
  `python3 frontend/serve.py`, then http://localhost:5173).
- [ ] The meaning score works: a search shows no "meaning score is unavailable" note. Locally
  this needs a fresh Bedrock key in `.env` (`python scripts/check_bedrock.py`); without it,
  most matches show as Fair.
- [ ] Shortly before the demo (the jobs refresh daily), rehearse once with the meaning score
  on and note down:
  - a sample resume whose first match makes sense today, and that job's title;
  - a skill to add to that resume that visibly moves a job up (a skill the job's card lists
    as not found);
  - a sample resume and city where changing **Within 25 miles** to **Within 100 miles** adds a
    job, and that job's town.
- [ ] Part 4 needs sign-in and saved jobs, which today run only on a local server with
  `ACCOUNTS_ENABLED=true`. On AWS they need the accounts go-live steps first.
- [ ] A Google account for the sign-in part, signed in once beforehand. Do not use an account
  with a real resume saved in it.
- [ ] Browser zoom at 100 to 125 percent, other tabs closed.

## 1. The problem (1 minute)

Job seekers get long lists of postings and no idea which ones fit them or why. JobConnect
reads a resume and shows open Mississippi jobs that fit, each with a plain explanation.

## 2. Browse without a resume (1 minute)

1. The home page, **Find jobs**, lists every open job, newest first. No resume needed.
2. Type a job title (for example "nurse") and a city with **Within 25 miles**, and select
   **Search jobs**. Open **See details** on one job, then **View and apply** goes to MDES.
3. Point out the "Rank these jobs for your resume" box beside the list.

## 3. Add a resume on the same page (3 minutes)

1. Clear the search box and select **Search jobs**. In the box beside the list, under "Or try
   a sample", choose the sample noted before the demo (each one is a made-up person). The
   same page now shows the jobs ranked for that resume; there is no second step.
2. Point out the first card (the job noted before the demo): the match label (a word, never
   a percentage), the skills the resume has, and the quick checks for degree, experience, and
   licenses. **View and apply** opens the job's page on the MDES job site, where people apply.
3. Open **See details**: why it fits, each requirement compared with the resume, and "How this
   match was scored".
4. On the right, "What we read from your resume": add the skill noted before the demo and
   select **Update matches**. The job that asks for it moves up, because the resume now
   mentions it.
5. Search within the ranked list: type a job title in the search box and select **Search
   jobs**. Only jobs with that word stay, still ranked for the resume.
6. Distance: type the noted city with **Within 25 miles** and search. Then change to **Within
   100 miles** and search again: the noted job farther away appears. Try **Sort these jobs:
   Nearest first**.

Have a second sample resume ready in case the first one's matches look odd that day.

## 4. No resume (2 minutes)

1. Go back and choose **Answer a few questions instead**.
2. Enter one job (for example Shift Supervisor at Example Market, From 2021 To Present, two
   lines of what you did), click a few common skills, choose an education level, and type a
   name. Point out the resume filling in on the right as you type; select **View larger**.
3. Select **Download PDF** (and **Download Word**, which can be edited).
4. Select **See my job matches**, then **Change your answers** to show the answers are kept.

## 5. Signed in (3 minutes)

1. **Sign in** with Google. With a saved resume, the site opens straight to its matches.
2. Select **Save** on two jobs, then open **My jobs**: set one to "I applied" and add a note.
3. **My account**: the saved resume (download or delete), corrections, and the weekly email
   (off until turned on). Mention that deleting the account deletes everything.

## 6. Trust and limits (1 minute)

Open **About** (link in the footer): how matches are chosen, what a match means, privacy, and
known limits. Points to say out loud:

- The jobs are real postings from the MDES job search, refreshed daily; people apply on the
  MDES job site.
- A match is not a hiring prediction.
- Email addresses and phone numbers are removed before a resume goes to the AI reader;
  signed-out resumes are not saved.

## If something goes wrong

- "The job service could not be reached": the API is not running or the address in
  `frontend/config.js` is wrong.
- Every match is Fair, with a "meaning score is unavailable" note: the Bedrock key expired
  (local) or Bedrock is unreachable. Matching still works on skills and requirements.
- Sign-in button missing: `googleClientId` in `frontend/config.js` is empty, or the site's
  address is not listed in the Google Cloud client's authorized JavaScript origins.
