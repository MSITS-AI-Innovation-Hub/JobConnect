"""
Configuration management for JobConnect.
"""

from pathlib import Path
from typing import List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # API Configuration
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_reload: bool = True
    log_level: str = "INFO"
    # Web origins allowed to call the API from a browser, comma-separated
    # (e.g. "https://jobconnect.example.org"). "*" allows any origin: development only.
    cors_allow_origins: str = "*"

    # Database
    database_url: str = "sqlite:///./jobconnect.db"

    # AWS Configuration
    aws_region: Optional[str] = None
    aws_access_key_id: Optional[str] = None
    aws_secret_access_key: Optional[str] = None
    aws_session_token: Optional[str] = None

    # AWS Bedrock
    # A Bedrock API key: works for Bedrock only, used instead of access keys when set
    aws_bearer_token_bedrock: Optional[str] = None
    bedrock_region: Optional[str] = None

    # Resume parser: "rule_based" (default, no external calls) or "bedrock_llm" (sends the
    # resume text, with email and phone removed, to the model below on Bedrock)
    resume_parser_type: str = "rule_based"
    # A US cross-region inference profile; Claude models on Bedrock are called through one
    bedrock_parser_model_id: str = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"

    # Job Sync
    job_sync_interval_hours: int = 6
    max_recommendations: int = 10

    # Resume Processing
    max_resume_size_mb: int = 5
    allowed_resume_types: str = "pdf,docx,txt"

    # Embedding Model
    # "local" (downloaded sentence-transformers model), "bedrock", or "hashing" (no model)
    embedding_provider: str = "local"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    # amazon.nova-2-multimodal-embeddings-v1:0 or amazon.titan-embed-text-v2:0
    bedrock_embedding_model_id: str = "amazon.nova-2-multimodal-embeddings-v1:0"
    bedrock_embedding_dimensions: int = 1024
    # Override the per-model score range in bedrock_embedder.SIMILARITY_RANGES
    bedrock_similarity_floor: Optional[float] = None
    bedrock_similarity_ceiling: Optional[float] = None

    # Accounts (docs/ACCOUNTS_PLAN.md): Google sign-in, stored resumes, weekly emails
    accounts_enabled: bool = False
    # OAuth client ID from Google Cloud Console; ID tokens must be issued for it
    google_client_id: Optional[str] = None
    # Signs JobConnect bearer tokens; a long random string, never committed
    session_secret: Optional[str] = None
    session_days: int = 7
    # Original resume files: "local" folder or "s3" bucket (encrypted with KMS)
    resume_storage: str = "local"
    resume_storage_dir: str = "var/resumes"
    resume_s3_bucket: Optional[str] = None
    # Weekly email: "outbox" writes files to email_outbox_dir; "ses" sends with Amazon SES
    email_sender: str = "outbox"
    email_outbox_dir: str = "var/outbox"
    email_from: Optional[str] = None
    # Base of links in emails (unsubscribe), e.g. the API's public address
    public_base_url: Optional[str] = None

    # Job source loaded at startup: "fixture" (synthetic samples) or "mdes" (postings
    # collected from the MDES job search by scripts/collect_mdes.py into mdes_store_path)
    job_source: str = "fixture"
    mdes_store_path: str = "data/mdes/collected.jsonl"
    # Optional S3 copy of that file, e.g. "s3://bucket/job-data/mdes/collected.jsonl": the
    # daily scripts/refresh_mdes.py downloads it, adds new postings, and uploads it back
    mdes_store_s3_uri: Optional[str] = None

    @property
    def cors_origins(self) -> List[str]:
        """CORS_ALLOW_ORIGINS as a list, without blanks or trailing slashes."""
        return [o.strip().rstrip("/") for o in self.cors_allow_origins.split(",") if o.strip()]

    # Project paths
    @property
    def project_root(self) -> Path:
        """Get project root directory."""
        return Path(__file__).parent.parent.parent

    @property
    def data_dir(self) -> Path:
        """Get data directory."""
        return self.project_root / "data"

    @property
    def fixtures_dir(self) -> Path:
        """Get fixtures directory."""
        return self.data_dir / "fixtures"

    @property
    def onet_dir(self) -> Path:
        """Get O*NET data directory."""
        return self.data_dir / "onet"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


# Global settings instance
settings = Settings()
