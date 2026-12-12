# JobConnect frontend

The JobConnect website, and the one used for the December demo: upload a resume (or answer
a few questions instead), see matching jobs with an explanation for each, fix what was
read, and (when the server has accounts on) sign in to keep a resume, save and track jobs,
and get a weekly job email.

Plain HTML, CSS, and JavaScript. No build step and no packages to install. Everything is in
this folder and it only talks to the API in `docs/API.md`, so another frontend (for example
one from the software development team) can replace it later without touching the backend.

The look follows mdes.ms.gov (its blue and gold, a clean sans-serif font) but uses the
JobConnect name, not the MDES logo, and the footer says it is not an official MDES site.

## Run it on your computer

1. Start the API in another terminal (from the project root):

   ```bash
   source venv/bin/activate
   uvicorn jobconnect.api.app:app --app-dir src --port 8000
   ```

2. Serve this folder (from the project root):

   ```bash
   python3 frontend/serve.py
   ```

   `serve.py` is Python's simple file server, set so the browser always checks for changed
   files. With plain `python3 -m http.server` the browser can keep running old scripts after
   an edit.

3. Open http://localhost:5173

On `localhost` the site calls the API at `http://localhost:8000`; anywhere else it calls the
API on AWS. Both are set in [config.js](config.js).

To try the local site against the API on AWS, run this once in the browser console, then
reload (remove it with `localStorage.removeItem("jobconnect.apiBaseUrl")`):

```js
localStorage.setItem("jobconnect.apiBaseUrl", "https://YOUR-API-ADDRESS")
```

## Pages

| Page | Address | What it shows |
|------|---------|---------------|
| Find jobs | `#/` | The one jobs page. Without a resume: every open job, newest first, 20 at a time with Show more. A box beside the list adds a resume: choosing a file (or a sample) ranks the same jobs for it at once, with no second click. With a resume: the ranked matches, 20 at a time up to 50, with what was read (editable, then Update matches) and kinds of work. The search box (job title or skill, city or ZIP code, distance, remote) works in both. Signed out, the resume is used once and not saved. Signed in without a saved resume, the file is saved to the account. Signed in with one, the jobs are ranked for it from the start, the search box starts from the email settings, and a new file ranks once, with a "Save as my resume" button to replace the saved one. "Show all jobs instead" switches back to the plain list. Sample resumes are never kept. After signing in, everyone lands here. The old addresses `#/match`, `#/results`, and `#/upload` (which moves to the resume box) lead here too. |
| No resume? | `#/build` | The resume builder: jobs with From and To years, skills and licenses (with one-click common ones), education, optional projects and awards (each starts empty with an Add button), name,
contact, and a summary, and where to work. A live preview shows the filled-in Classic resume; it downloads as PDF or Word, and when signed in "Save as my resume" keeps the Word file and the exact answers in the account. Also finds matches from the answers. |
| About | `#/about` | How matches are chosen, what a match means, privacy, where the data comes from, and known limits. Linked from the footer. |
| My jobs | `#/saved` | Signed in only: saved jobs with a status (Saved, Applied, Interviewing, Offer, Not selected), a note, filter tabs with counts, and Remove. |
| Sign in / My account | `#/account` | Signed out: Google sign-in. Signed in: the saved resume and what was read from it, the weekly email, sign out, and delete account. No job lists. |

Each job is a compact card: the posting's basics and the skills you have and are missing on
the left, and on a dark panel the match
(a word and a ring, never a percentage) with quick checks for skills, degree, experience,
and licenses. Clicking a card opens the details: why it fits, skills found and missing,
each requirement compared with the resume, how it was scored, and the full posting, set
out as headings, short paragraphs, and bullet lists, with legal notes folded away.

The jobs are real postings from the public MDES job search (the newest 30 days statewide,
refreshed once a day); "View and apply" opens the job's page on the MDES job site.

For demos, the upload form has "Or try a sample resume" buttons (Nurse, Truck driver, Data
analyst, Software engineer): made-up resumes in `samples/`, copied from the backend's test
resumes, sent through the normal upload. `demoNotice` in `config.js` can show a notice under
the header; it is `""` (no notice) now that the jobs are real. Job lists can be sorted (best
match, nearest first when distances are shown, newest first); this reorders the jobs already
returned. Saving and removing jobs show a short message at the bottom of the window. Each page
sets the browser tab title.

Every job card and the details have a Save button when sign-in is on; signed out, it opens
sign-in with a note saying why. The city box also takes a ZIP code, and a Distance choice
(that town only, or within 10, 25, 50, or 100 miles; 25 by default) adds nearby towns; cards
then show how far away each job is.

Job lists appear only under Find jobs, ranked when a resume is in use. After signing in you
go to Find jobs.

## Tests

```bash
cd frontend
npm test
```

These cover the helpers in `js/format.js` (labels, file checks, error messages, safe links,
distances) and the resume builder's `js/resume-model.js` (answers to the matching profile
and to the draft for the formatted resume, job years from dates, checks). The formatted
resume itself is made by the API (`POST /resumes/build`, tested in `tests/test_resume_build.py`).
The pages themselves were tested in a browser against a local API and the API on AWS, using
fictional sample resumes:

- PDF, Word, and text resumes, chosen and dragged in; wrong type, empty, too large, and a
  text file renamed to .pdf
- editing skills and re-ranking; city with a state ("Jackson MS"); job details dialog
- phone width (no sideways scrolling, also with every "How this match was scored" open);
  the API being down
- on a local server with accounts on and a locally issued session: saving the same and a new
  resume, the Download button (the file it builds was checked, not saved), deleting the
  resume, saving corrections and email settings, an expired session, deleting the account

After the page split (Find jobs and My account), checked with a locally issued session on a
real local account, using only actions that change nothing: saved-resume matches, the city
filter (including clearing it), My account showing no jobs, the "different resume" search
with a fictional file, an ended session landing on sign-in with a note, menu highlighting,
and phone width. Saving, replacing, and deleting on My account were tested before the split
and their code did not change, apart from where the success messages point.

Saved jobs, distance, and the resume builder were tested against a local API on a copy of
the database, with a throwaway test account (never the real one): saving and unsaving from
cards, a signed-out Save going to sign-in, status changes and notes (keeping focus on the
control), Jackson within 25 and 100 miles, the builder's checks, matches from the answers and
back again with the answers kept, the print content (the browser's print dialog itself was
not opened), and "Save as my resume" (the stored file and profile were checked). Phone width
was checked for the new pages.

The demo polish (2026-11-16) was checked with screenshots from headless Chrome at 1440 and 375
pixels wide: home, a sample search, sorting, job details, the builder and its printed resume
(print styles applied), About, and, on a copy of the database with a throwaway account, Find
jobs with a saved resume, My jobs, and My account. A script also checked every page for form
controls without labels, buttons without names, repeated ids, and one main heading; it found
none. Text colors added for the demo pass have a contrast ratio of at least 4.8 to 1.

The formatted resume (2026-11-16): the Classic design was chosen from three drawn for a
made-up person. Checked by eye as a PDF and in the builder's preview at 1440 and 375 pixels;
PDF and Word were downloaded through the page and opened (the Word file's formatting was read
back from the file, since nothing here draws Word files the way Word does); "Save as my
resume" was run on a throwaway account and stored the Word file and the exact answers.

Not checked by eye: the keyboard focus ring on the file chooser (the rules were checked to
apply, but the test browser had no window focus).

## Files

| File | What it does |
|------|--------------|
| `index.html` | Page frame: header, footer, job details dialog, security policy |
| `serve.py` | Development server that turns off browser caching |
| `logo.svg` | Logo (a lowercase j with a gold dot) and browser tab icon |
| `config.js` | API address, Google client ID, and the optional notice under the header |
| `styles.css` | All styling (MDES colors) |
| `js/app.js` | Routing, the job details dialog, and the builder's where-to-work fields |
| `js/jobs.js` | The Find jobs page: browsing, adding a resume, and ranked matches |
| `js/posting-format.js` | Posting text as headings, short paragraphs, and bullet lists, with legal notes set apart (no page access; tested in Node) |
| `js/browse-model.js` | Browse helpers with no page access (query, summary line, snippet) |
| `js/routes.js` | Page addresses shared by several modules |
| `js/account.js` | Google sign-in and the My account page |
| `js/saved.js` | Save buttons and the My jobs page |
| `js/builder.js` | The resume builder page, its preview, and downloads |
| `js/about.js` | The About page |
| `samples/` | Made-up sample resumes for the "try a sample" buttons |
| `js/resume-model.js` | Builder answers to profile and resume (pure, tested) |
| `js/components.js` | Job cards, job details, editable profile |
| `js/api.js` | Calls to the API; turns every error into one message |
| `js/format.js` | Pure helpers (tested with `npm test`) |
| `js/dom.js` | Builds page elements; text always goes in as text, never as HTML |

## Before putting it online

- Host it on any static host (Netlify, Cloudflare Pages, GitHub Pages, S3). There is nothing
  to build; upload this folder.
- Set `CORS_ALLOW_ORIGINS` on the API to the site's address.
- If the API address changes, update `config.js` and the `connect-src` line of the security
  policy in `index.html`.

### Sign-in

Sign-in only appears when the API has `ACCOUNTS_ENABLED=true` and `config.js` has a
`googleClientId`. To set it up:

1. In Google Cloud Console, create an OAuth client ID of type "Web application".
2. Under "Authorized JavaScript origins", add the site's address and
   `http://localhost:5173`.
3. Put the client ID (ends in `.apps.googleusercontent.com`) in `config.js`, and the same ID
   in the API's `GOOGLE_CLIENT_ID`. The client secret is not used; never put it here. The
   current ID is already in `config.js`; a hosted copy only needs its address added to the
   authorized origins.

Real Google sign-in was tested on `http://localhost:5173` with a test user: signing in,
saving a resume, saving email settings, and seeing matches (then on My account, now on Find
jobs). Where sign-in lands after the page split has not been clicked through yet. While the Google
app is in "Testing", only accounts listed as test users can sign in.

Google's button sets inline styles, so the security policy in `index.html` allows inline
styles (`style-src 'unsafe-inline'`). Scripts are still limited to this site and Google's
sign-in script.

## Privacy

- The resume and what was read from it are kept in the page's memory only; reloading the
  page clears them. So are the builder's answers. To make the resume file and its preview
  they are sent to `POST /resumes/build`, which keeps and logs nothing; the Word file is kept
  only when the user chooses "Save as my resume". Name, phone, email, and summary are never
  part of the profile sent for matching.
- A signed-in session is kept in `sessionStorage`, so it ends when the tab is closed.
- No analytics or tracking. The only outside resources are Google Fonts and, when sign-in is
  on, Google's sign-in script.
