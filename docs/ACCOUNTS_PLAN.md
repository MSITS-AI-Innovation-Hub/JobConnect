# Accounts, Stored Resumes, and Weekly Job Emails

**Status:** In progress (started 2026-11-15). Built and tested locally; not on AWS.
**Approval:** MDES approved storing job seekers' resumes and emailing them job matches
(reported 2026-11-15). This replaces the earlier rule that resumes are never stored.

## What users get

1. Sign in with Google.
2. Upload a resume once. JobConnect keeps the original file and the profile read from it.
3. Fix the profile if something was misread; the corrected version is what is used.
4. See matching jobs any time without uploading again.
5. Opt in to a weekly email of new matching jobs, with a one-click unsubscribe link.
6. Download or delete the stored resume, or delete the whole account.

Anyone can still use the site without signing in. Those uploads are not stored, as before.

## Why this saves AI reader cost

The AI reader costs about 2 cents a resume. With accounts:

- A resume is read once when uploaded. Weekly emails and repeat visits rank jobs from the
  stored profile and never call the AI reader.
- Uploading the same file again is recognized by its fingerprint (SHA-256 of the bytes) and
  the stored profile is reused.
- A profile produced by the fallback reader (AI unavailable) is marked as such, so the next
  upload of the same file is read by the AI reader once it is available.

## How it works

```
Browser (Google button) --ID token--> POST /auth/google --> verify with Google's keys
                                                         --> find or create user
                                     <-- JobConnect bearer token (7 days)

Bearer token --> /me, /me/resume, /me/recommendations, /me/preferences

Weekly (scheduled task, not inside the web server):
  for each opted-in user: rank jobs from the stored profile
                          drop jobs already emailed, keep the best few
                          render the email, send it, record what was sent
```

- **Sign-in:** the frontend uses Google Identity Services and sends the ID token to the
  backend once. The backend checks the signature, audience (our client ID), issuer, and that
  the email is verified, then issues its own short bearer token. No cookies, so CORS stays
  simple.
- **Storage:** user, resume, and email-log tables in the same database as the jobs
  (`DATABASE_URL`). Original files go to a file store: a local folder in development, an S3
  bucket with server-side encryption on AWS. One current resume per user; a new upload
  replaces the old file.
- **Email:** an email is rendered as HTML plus plain text. In development it is written to a
  local outbox folder to preview in a browser. On AWS it is sent with Amazon SES.
- **Scores in emails:** Strong / Good / Fair labels, not percentages, as in the rest of the app.

## Data kept per user

| What | Why | Deleted when |
|---|---|---|
| Google account id, email, name | Sign-in and sending emails | Account deleted |
| Original resume file | Re-read when the reader improves; download | New upload, resume deleted, or account deleted |
| Parsed profile (and the user's corrections) | Ranking and emails without re-reading | Same as the file |
| File fingerprint, which reader produced the profile | Skip re-reading the same file | Same as the file |
| Email preferences, unsubscribe token | Weekly emails | Account deleted |
| Jobs already emailed (job id, date) | Do not send the same job twice | Account deleted |

Logs record user ids and counts only, never email addresses, names, or resume content.

## Settings

| Setting | Default | Purpose |
|---|---|---|
| `ACCOUNTS_ENABLED` | `false` | Turns on sign-in and the `/me` endpoints |
| `GOOGLE_CLIENT_ID` | none | OAuth client ID from Google Cloud Console (Hailey or Niraj creates it) |
| `SESSION_SECRET` | none | Signs JobConnect bearer tokens; a long random string kept out of Git |
| `RESUME_STORAGE` | `local` | `local` folder or `s3` |
| `RESUME_STORAGE_DIR` / `RESUME_S3_BUCKET` | `var/resumes` / none | Where files go |
| `EMAIL_SENDER` | `outbox` | `outbox` (write files) or `ses` |
| `EMAIL_FROM`, `PUBLIC_BASE_URL` | none | Sender address; base of unsubscribe links |

## Build steps

1. [x] Plan (this file)
2. [x] User, resume, and email-log tables; local and S3 file stores
3. [x] Google sign-in and JobConnect bearer tokens
4. [x] `/me` endpoints: profile, resume upload with fingerprint reuse, download, delete,
   preferences, recommendations, delete account
5. [x] Weekly email: pick jobs, render HTML and text, outbox and SES senders,
   `scripts/send_digests.py`, unsubscribe link
6. [x] Tests (fictional users only) and API docs

A preview of the weekly email (fictional user, sample jobs):

![Weekly email preview](images/digest_preview.png)

## Needed before going live on AWS (each needs Niraj's OK)

1. **A database that survives deploys.** Today's SQLite file is rebuilt inside the container
   at every start, so accounts would be lost. Option: Amazon RDS for PostgreSQL, smallest size
   (roughly $15 to $20 a month).
2. **S3 bucket** for resume files, private, encrypted (a few cents a month at this size).
   The task role needs `s3:PutObject`, `s3:GetObject`, and `s3:DeleteObject` on the
   `resumes/` prefix, `s3:ListBucket` on the bucket (deleting an account removes every file
   under the user's folder), and use of the bucket's KMS key.
3. **Google OAuth client ID** for the frontend's address.
4. **Amazon SES**: verify the sender address or domain and request production access (new
   accounts can only email verified addresses). Check the MSU organization policy allows SES
   for the app's role; the same kind of policy currently blocks Claude.
5. **Weekly schedule**: an EventBridge Scheduler rule that runs the digest script as a one-off
   ECS task. Not a timer in the web server, which runs 1 to 2 copies and would send twice.
   A real send skips anyone emailed in the last 6 days, so a retried run is safe, and holds
   the email (to retry next run) when the meaning score is unavailable.
6. **Real job data.** Until MDES jobs are loaded, every job is synthetic, so weekly emails go
   only to test accounts. Through SES, sample jobs are left out of every email (a user whose
   only new matches are sample jobs gets none) unless the send script is told to allow them.
