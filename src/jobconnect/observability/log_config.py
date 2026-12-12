"""
Send JobConnect's own log lines (logger "jobconnect" and its children) to stdout.

Uvicorn configures only its own loggers, so without this our INFO request logs are
dropped. On AWS, stdout goes to CloudWatch Logs. Log lines never contain resume text,
filenames, or parsed profiles (see api/routes.py).
"""

import logging
import sys
from typing import Optional

from jobconnect.config import settings

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def configure_logging(level: Optional[str] = None) -> logging.Logger:
    """Attach one stdout handler to the "jobconnect" logger; safe to call more than once."""
    logger = logging.getLogger("jobconnect")
    if not any(getattr(h, "jobconnect_stdout", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        handler.jobconnect_stdout = True
        logger.addHandler(handler)
    logger.setLevel((level or settings.log_level).upper())
    return logger
