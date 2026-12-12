# Security Notes

What the PoC did, and what a production version would still need.

## In place during the PoC

- **Secrets:** never in Git. Locally in `.env` (ignored); on AWS in SSM Parameter Store
  (database URL, session secret). AWS access through IAM roles, not keys.
- **Least privilege:** the API's task role may call only the Bedrock models it uses, read
  and write only its own S3 prefixes; the refresh task may only touch the job data prefix.
  Templates in `deploy/`.
- **Personal data:** without sign-in, resumes are processed in memory and not stored.
  Email and phone are removed from resume text before it goes to Bedrock. Logs hold
  counts, status, and timings only, never resume content. Saved resumes are in a private,
  encrypted (SSE-KMS) S3 bucket and are deleted with the account.
- **Accounts:** Google ID tokens are verified by the API, which then issues its own signed
  token that expires after 7 days.
- **Inputs:** file type, size, and content checks on uploads; Pydantic validation on all
  requests.
- **Website:** a Content-Security-Policy allows scripts only from the site and Google
  sign-in; the API allows calls only from the website's address (CORS) in the deployed
  version.
- **AI output:** the AI reader returns a fixed structure; facts not found in the resume
  text are dropped, and years are computed in code. Matches are advisory, labeled in words,
  and always shown with a no-hiring-guarantee notice.
- **Cost guard:** an AWS budget alert, and a cap of two API containers.

## Still needed before production

- Formal security review and penetration test; rate limiting and bot protection on uploads
  (each AI read costs money).
- Privacy review of resume retention, Bedrock data handling, and scanned pages that include
  contact details.
- Accessibility review (WCAG 2.1 AA) of the website.
- Monitoring and alerting beyond logs and budgets; backups and restore tested; staging
  environment and CI/CD.
- An official data agreement or feed with MDES instead of the public job search.
- Ownership and support plan for the service.
