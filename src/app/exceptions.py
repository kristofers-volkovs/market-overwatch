"""Errors the app layer raises to the layers above."""

from src.configs import BaseAppError


class InvalidScrapeTargetError(BaseAppError):
    """The scraper rejected the URL; msg is its reason."""


class ScrapeAlreadyRunningError(BaseAppError):
    """A scrape is still running; only one runs at a time."""


class FilterFormError(BaseAppError):
    """The filter form could not be read, or the scraper refused the filters."""


class FilterInputError(BaseAppError):
    """Filter input the owner typed or picked is not usable; msg is shown to the owner."""


class UnknownSourceError(BaseAppError):
    """No scraper is registered for a product's source; a wiring mistake."""
