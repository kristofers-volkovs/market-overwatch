"""Errors the app layer raises to the layers above."""

from src.configs import BaseAppError


class InvalidScrapeTargetError(BaseAppError):
    """The scraper rejected the URL; msg is its reason."""


class FilterFormError(BaseAppError):
    """The filter form could not be read, or the scraper refused the filters."""


class FilterInputError(BaseAppError):
    """Filter input the owner typed or picked is not usable; msg is shown to the owner."""


class UnknownSourceError(BaseAppError):
    """No scraper is registered for a product's source; a wiring mistake."""


class DuplicateTargetError(BaseAppError):
    """An equal target is already watched."""


class TargetNotFoundError(BaseAppError):
    """No such target, or it was removed."""


class ScanAlreadyQueuedError(BaseAppError):
    """The target has a scan waiting or running."""


class SettingInputError(BaseAppError):
    """What the owner typed for a setting is refused; msg is shown to the owner."""


class ErrorNotFoundError(BaseAppError):
    """No error is saved under that id."""
