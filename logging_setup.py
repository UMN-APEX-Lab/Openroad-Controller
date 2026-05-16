"""Central logging configuration.

Replaces the original hand-rolled ``logger()`` (which silently failed if the
log directory was missing and had no severity levels). Everything now goes to:

* the console, with severity-coloured, human-readable lines, and
* ``<LOG_DIR>/openroad_main_log.txt``, with full detail including tracebacks.

Use :func:`get_logger` everywhere instead of ``print`` so the user can always
see *what* happened and find the same record in the log file afterwards.
"""

import logging
import os
import sys

LOG_FILE_NAME = "openroad_main_log.txt"

try:  # optional: nicer console output, but never required
    from termcolor import colored
except Exception:  # noqa: BLE001 - termcolor is a convenience only

    def colored(text, *_args, **_kwargs):  # type: ignore[misc]
        return text


_CONSOLE_COLORS = {
    logging.DEBUG: "cyan",
    logging.INFO: "white",
    logging.WARNING: "yellow",
    logging.ERROR: "red",
    logging.CRITICAL: "red",
}


class _ConsoleFormatter(logging.Formatter):
    def format(self, record):
        message = super().format(record)
        return colored(message, _CONSOLE_COLORS.get(record.levelno, "white"))


def setup_logging(log_dir: str, verbose: bool = False) -> logging.Logger:
    """Configure and return the root controller logger.

    Args:
        log_dir: Directory for the persistent log file. Created if missing.
        verbose: If True, the console also shows DEBUG-level messages.

    The function is idempotent: calling it twice will not duplicate handlers.
    """
    logger = logging.getLogger("openroad_controller")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    if logger.handlers:  # already configured
        return logger

    console = logging.StreamHandler(stream=sys.stdout)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(_ConsoleFormatter("[%(levelname)s] %(message)s"))
    logger.addHandler(console)

    # The file handler must never crash the run; fall back to console-only.
    try:
        os.makedirs(log_dir, exist_ok=True)
        file_handler = logging.FileHandler(
            os.path.join(log_dir, LOG_FILE_NAME), encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s",
                              datefmt="%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(file_handler)
        logger.debug("Logging to %s", os.path.join(log_dir, LOG_FILE_NAME))
    except OSError as exc:
        logger.warning(
            "Could not open log file in %s (%s). Continuing console-only.",
            log_dir, exc,
        )

    return logger


def get_logger() -> logging.Logger:
    """Return the controller logger (assumes :func:`setup_logging` ran)."""
    return logging.getLogger("openroad_controller")
