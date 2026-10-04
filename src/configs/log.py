"""Process-wide logging configuration, installed by configure_logging() from main()."""

import logging
from typing import ClassVar

LOG_FORMAT = "%(asctime)s - %(levelname)s: %(message)s (%(filename)s:%(lineno)d)"
NOISY_LIBRARY_LOGGERS = ("discord", "httpx")


class LoggingFormatter(logging.Formatter):
    """Colours each record by level; the layout is LOG_FORMAT for every level."""

    RESET: ClassVar[str] = "\x1b[0m"
    COLOURS: ClassVar[dict[int, str]] = {
        logging.DEBUG: "\x1b[1;20m",
        logging.INFO: "\x1b[38;20m",
        logging.WARNING: "\x1b[33;20m",
        logging.ERROR: "\x1b[31;20m",
        logging.CRITICAL: "\x1b[1;41m",
    }

    def __init__(self) -> None:
        super().__init__(LOG_FORMAT)
        self.__formatters_by_level = {
            level: logging.Formatter(colour + LOG_FORMAT + self.RESET)
            for level, colour in self.COLOURS.items()
        }

    def format(self, record: logging.LogRecord) -> str:
        formatter = self.__formatters_by_level.get(record.levelno)
        if formatter is None:
            return super().format(record)
        return formatter.format(record)


def configure_logging(*, level: str) -> None:
    """Install the single root handler (replacing any existing ones) and set levels."""
    handler = logging.StreamHandler()
    handler.setFormatter(LoggingFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    library_level = logging.NOTSET if level == "DEBUG" else logging.WARNING
    for name in NOISY_LIBRARY_LOGGERS:
        logging.getLogger(name).setLevel(library_level)
