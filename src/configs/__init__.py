"""Set up once, used throughout: settings, logging setup, error machinery. Imports nothing from src."""

from src.configs.exceptions import (
    BaseAppError,
    collect_chain,
    describe_exception,
    error_context,
    handle_error,
    render_error,
    without_home_directory,
)
from src.configs.log import configure_logging
from src.configs.settings import Settings

__all__ = [
    "BaseAppError",
    "Settings",
    "collect_chain",
    "configure_logging",
    "describe_exception",
    "error_context",
    "handle_error",
    "render_error",
    "without_home_directory",
]
