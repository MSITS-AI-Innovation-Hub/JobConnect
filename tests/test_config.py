"""
Tests for application configuration.
"""

from jobconnect.config import Settings


def test_settings_defaults(monkeypatch):
    """Settings load with documented defaults when no env vars are set."""
    monkeypatch.delenv("MAX_RESUME_SIZE_MB", raising=False)
    settings = Settings(_env_file=None)

    assert settings.max_resume_size_mb == 5
    assert settings.job_source == "fixture"
    assert settings.fixtures_dir.name == "fixtures"
    assert settings.fixtures_dir.exists()


def test_settings_env_override(monkeypatch):
    """Environment variables override defaults, case-insensitively."""
    monkeypatch.setenv("max_resume_size_mb", "2")
    settings = Settings(_env_file=None)

    assert settings.max_resume_size_mb == 2


def test_cors_origins_parsed(monkeypatch):
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", " https://a.example.org/, ,https://b.example.org ")
    settings = Settings(_env_file=None)

    assert settings.cors_origins == ["https://a.example.org", "https://b.example.org"]


def test_cors_defaults_to_any_origin(monkeypatch):
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    assert Settings(_env_file=None).cors_origins == ["*"]


def test_configure_logging_adds_one_handler():
    import logging

    from jobconnect.observability.log_config import configure_logging

    logger = configure_logging("info")
    configure_logging("info")
    ours = [h for h in logger.handlers if getattr(h, "jobconnect_stdout", False)]
    assert len(ours) == 1
    assert logger.level == logging.INFO
    assert logging.getLogger("jobconnect.api").getEffectiveLevel() == logging.INFO
