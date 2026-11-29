"""Errors shared by every scraper."""

from src.configs import BaseAppError


class ScraperError(BaseAppError):
    """A scraper could not fetch or read a source site."""
