"""Logging: console output plus one log file per execution."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

LOGGER_NAME = "wfqa"
FORMAT = "%(asctime)s | %(levelname)-7s | %(execution_id)s | %(message)s"


class _ExecutionFilter(logging.Filter):
    def __init__(self, execution_id: str = "-"):
        super().__init__()
        self.execution_id = execution_id

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "execution_id"):
            record.execution_id = self.execution_id
        return True


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def setup_logging(log_dir: Path | None = None, execution_id: str = "-", level: int = logging.INFO,
                  console: bool = True) -> Path | None:
    """Configure the 'wfqa' logger. Returns the execution log path, if any."""
    logger = get_logger()
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger.setLevel(level)
    logger.propagate = False
    fmt = logging.Formatter(FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
    flt = _ExecutionFilter(execution_id)

    if console:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(fmt)
        ch.addFilter(flt)
        logger.addHandler(ch)

    log_path = None
    if log_dir is not None:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{execution_id}.log"
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(flt)
        logger.addHandler(fh)
    return log_path


def close_logging() -> None:
    logger = get_logger()
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
