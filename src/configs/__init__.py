"""Set up once, used throughout: settings, logging setup, error machinery. Imports nothing from src."""

from src.configs.exceptions import (
    AppContext,
    BaseAppError,
    collect_chain,
    error_context,
    handle_app_error,
)
from src.configs.log import configure_logging
from src.configs.settings import Settings

__all__ = [
    "AppContext",
    "BaseAppError",
    "Settings",
    "collect_chain",
    "configure_logging",
    "error_context",
    "handle_app_error",
]
