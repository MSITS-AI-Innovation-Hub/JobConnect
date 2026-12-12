# JobConnect API image for AWS (ECS Express Mode on Fargate) or any container host.
# Embeddings come from Amazon Bedrock, so the local model and torch are not installed.
#
#   docker build -t jobconnect-api .
#   docker run --rm -p 8000:8000 --env-file .env jobconnect-api
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Editable install keeps data/ next to src/ (settings.project_root is the source path)
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install -e ".[aws]"

COPY scripts ./scripts
COPY data ./data
# O*NET catalog (public, CC BY 4.0), downloaded once at build time, never per request
RUN python scripts/load_onet.py

# Run as a non-root user; only the database directory is writable
RUN useradd --create-home --uid 10001 app && mkdir -p /app/var && chown app /app/var
USER app

ENV DATABASE_URL=sqlite:////app/var/jobconnect.db \
    EMBEDDING_PROVIDER=bedrock \
    LOG_LEVEL=INFO \
    PORT=8000

EXPOSE 8000
CMD ["sh", "scripts/start.sh"]
