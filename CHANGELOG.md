# Changelog

## 1.0.0 (PoC closeout, December 2026)

Final Proof of Concept release for the Mississippi AI Innovation Hub.

- Always-visible "no hiring guarantee" notice and "Listings updated as of" date
- Scanned PDF resumes read from page pictures by the AI reader
- Degrees in progress recognized; postings for current students marked
- Ranker heuristic-v3: requirements read from descriptions, occupation and title parts,
  duplicate postings grouped
- Job filters: education, years of experience, job type, distance from a city or ZIP code
- Resume builder for people without a resume
- Optional Google sign-in: saved resume, saved and tracked jobs, weekly email (not switched on)
- Daily job refresh from the MDES WINGS job search (with MDES approval), on AWS
- AI resume reader (Claude Sonnet 4.5 on Amazon Bedrock) with rule-based fallback
- Amazon Nova embeddings; PostgreSQL on RDS; deployment on ECS Fargate and Amplify

## 0.5.0 (November 2026)

- End-to-end API: resume upload to explained job matches
- Rule-based resume reader, O*NET occupation matching, synthetic job database, hybrid
  ranking with explanations
