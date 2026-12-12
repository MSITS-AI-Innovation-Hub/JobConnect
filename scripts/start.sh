#!/bin/sh
# Container start: load the jobs (JOB_SOURCE: synthetic samples by default) and their embeddings
# into the database, then serve the API. If the sync fails (for example Bedrock access is missing),
# the API still starts; /status and the recommendation warnings show what is missing.
set -u

if ! python scripts/sync_jobs.py; then
    echo "start: job sync did not finish; serving with the data that was saved" >&2
fi

# Keep-alive longer than the load balancer's 60 s idle timeout avoids sporadic 502s.
exec uvicorn jobconnect.api.app:app --host 0.0.0.0 --port "${PORT:-8000}" \
    --proxy-headers --forwarded-allow-ips "*" --timeout-keep-alive 65 --no-server-header
