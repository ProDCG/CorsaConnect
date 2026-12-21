"""Centralized logging configuration and access-log noise filtering."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import sys

_ACCESS_LINE_RE = re.compile(r'"(?P<method>[A-Z]+)\s+(?P<path>[^\s?"]+)[^"]*"\s+(?P<status>\d{3})')

_QUIET_GET_PATHS: frozenset[str] = frozenset({
    "/rigs",
    "/groups",
    "/groups/",
    "/server/list",
    "/server/status",
    "/server/spectate/status",
    "/carpool",
    "/mappool",
    "/branding",
    "/catalogs",
    "/health",
    "/stream/live",
    "/car_presets",
    "/presets",
    "/telem_config",
    "/settings",
})


class QuietPollingFilter(logging.Filter):
    """Filter out repetitive 200 OK polling/heartbeat HTTP access logs."""

    @staticmethod
    def _normalize_path(path: str) -> str:
        clean = path.split("?", 1)[0]
        if clean.startswith("/api/"):
            clean = clean[4:]
        elif clean == "/api":
            clean = "/"
        return clean

    @classmethod
    def _is_noisy_request(cls, method: str, path: str, status_code: int) -> bool:
        if status_code != 200:
            return False
        norm = cls._normalize_path(path)
        m = method.upper()
        if m == "GET":
            if norm in _QUIET_GET_PATHS:
                return True
            if norm.startswith("/rigs/") and norm.endswith("/mode"):
                return True
        elif m == "POST":
            if norm.startswith("/rigs/") and norm.endswith("/status"):
                return True
        return False

    def filter(self, record: logging.LogRecord) -> bool:
        """Return False to drop routine 200 OK polling requests."""
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            try:
                method = str(args[1])
                path = str(args[2])
                status_code = int(args[4])
                if self._is_noisy_request(method, path, status_code):
                    return False
            except (TypeError, ValueError):
                pass

        msg = record.getMessage()
        match = _ACCESS_LINE_RE.search(msg)
        if match:
            try:
                status_code = int(match.group("status"))
                if self._is_noisy_request(match.group("method"), match.group("path"), status_code):
                    return False
            except ValueError:
                pass
        return True


def setup_logging(app_name: str, log_file: str, level: int = logging.INFO) -> None:
    """Configure console + rotating file logging and suppress polling noise."""
    repo_root = Path(__file__).resolve().parent.parent
    log_path = Path(log_file)
    if not log_path.is_absolute():
        log_path = repo_root / log_path
    log_path.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    # When stderr is redirected to a file (e.g. START_ADMIN.bat -> ridge_crash.log),
    # only emit warnings/errors to avoid unbounded duplicate crash logs.
    try:
        if not sys.stderr.isatty():
            stream_handler.setLevel(logging.WARNING)
    except Exception:
        pass

    file_handler = RotatingFileHandler(
        str(log_path),
        maxBytes=2_097_152,
        backupCount=1,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    logging.basicConfig(
        level=level,
        handlers=[stream_handler, file_handler],
        force=True,
    )

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, QuietPollingFilter) for f in access_logger.filters):
        access_logger.addFilter(QuietPollingFilter())

    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger(f"ridge.{app_name}").debug("Logging initialized -> %s", log_path)
