"""Errors the app layer raises to the layers above."""

from src.configs import BaseAppError


class InvalidScrapeUrlError(BaseAppError):
    """The scraper rejected the URL; msg is its reason."""


class ScrapeAlreadyRunningError(BaseAppError):
    """A scrape is still running; only one runs at a time."""
