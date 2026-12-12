# Limitations and Disclaimer

## Disclaimer

This repository contains code and supporting materials developed as part of a Mississippi
Artificial Intelligence Innovation Hub Proof of Concept project. The contents are provided
for prototype demonstration purposes. They are not production ready by default and may
include simplified workflows, incomplete security guardrails, placeholder integrations, or
reduced controls appropriate only for a Proof-of-Concept environment.

The repository should not be used with production data or in production environments
without additional architecture, security, privacy, testing, and stakeholder review.

JobConnect recommends matches; it does not guarantee eligibility, interviews, or hiring,
and it is not an official MDES service.

## Known limitations

**Matching**
- Ranking weights are a tuned heuristic checked on 312 AI-drafted grades for six fictional
  resumes, not a trained or validated model.
- Skills match by exact name; differently worded skills ("MS Excel" vs "Excel") can be
  missed.
- A job asking for far more years than the person has can still show as a Good match on
  meaning; the experience filter hides it.
- Results for students and career changers are weaker (few internships are posted, and all
  past job titles count the same).

**Resume reading**
- The rule-based reader (used when Bedrock is off or fails) is much less accurate (about
  68% against 93%), especially for skills.
- Scanned PDFs need the AI reader; pages are sent with contact details visible; about one
  page in 140 lost part of its text in testing.

**Job data**
- Depends on the public WINGS search; there is no official MDES feed or API. A site change
  can break the collector.
- Postings filled early stay listed until 45 days after posting; some titles may be missed.
- No guard yet against a nightly collection that is suddenly much smaller than usual.

**Operations**
- Not load tested; one or two small containers.
- Weekly job emails are built but not switched on (no Amazon SES setup).
- No formal security, privacy, or accessibility review was done.
- Single AWS sandbox account, no staging environment, no automated CI/CD pipeline; deploys
  were manual (see DEPLOY_AWS.md).

## Out of scope

- Applying to jobs on a person's behalf, or any hiring or eligibility decision.
- Integration with MDES internal systems or accounts.
- Training a model from scratch.

## Dependency licenses

The code in this repository is MIT licensed. Note that PyMuPDF (PDF reading) is licensed
under the GNU AGPL 3.0 or a commercial license from Artifex: running a modified service for
others may carry AGPL obligations, so review this before any wider use or swap in a
permissively licensed PDF library. O*NET data is used under CC BY 4.0 with the attribution
shown on the website and in the README.
